"""The ontology: operator labels, phases and tags from ``beehave.yaml``."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

import beehave
from beehave import hashing, simplify_guards
from beehave.cli import main
from beehave.config import Config, config_from_dict, load_config
from beehave.diagnostics import Severity
from beehave.errors import ConfigError
from beehave.flatten import flatten
from beehave.graph import Condition, Edge, Guard, Literal, Operator, Outcome
from beehave.ontology import (
    Ontology,
    OntologyEntry,
    apply_ontology,
    ontology_coverage,
    render_template,
)
from beehave.parsers import parse_string
from beehave.render import to_dot, to_json, to_mermaid, to_text
from beehave.render._common import edge_label
from beehave.walk import build_graph
from tests.conftest import EXAMPLES, tree_xml

if TYPE_CHECKING:
    from pathlib import Path

    from beehave.flatten import FlatTree
    from beehave.graph import ActionGraph

MODEL = '<TreeNodesModel><Condition ID="IsBatteryOK"/><Condition ID="IsNear"/></TreeNodesModel>'
MISSION = (
    "<Sequence>"
    "<IsBatteryOK/>"
    '<FlyTo goal="{survey_point}"/>'
    '<SubTreePlus ID="Home" __autoremap="true"/>'
    "</Sequence>"
)
HOME = '<BehaviorTree ID="Home"><Sequence><FlyTo goal="base"/><Land/></Sequence></BehaviorTree>'
ONTOLOGY = {
    "phases": ["Transit", "Return", "Land"],
    "actions": {
        "FlyTo": {
            "label": "Flying to {goal}",
            "phase": "Transit",
            "kind": "motion",
            "target": "{goal}",
            "in": {"Home": {"label": "Flying home", "phase": "Return"}},
        },
        "Land": "Landing",
    },
    "conditions": {"IsBatteryOK": {"label": "battery OK", "negated": "battery low"}},
}


def _config(ontology: Any = None, **other: Any) -> Config:
    return config_from_dict({"ontology": ONTOLOGY if ontology is None else ontology, **other})


def _labelled(
    body: str = MISSION, extra: str = HOME + MODEL, ontology: Any = None, **other: Any
) -> ActionGraph:
    config = _config(ontology, **other)
    flat = flatten(parse_string(tree_xml(body, extra=extra), config=config, source="t.xml"))
    return apply_ontology(build_graph(flat), flat, config.ontology)


def _codes(graph: ActionGraph) -> list[str]:
    return [d.code for d in graph.diagnostics]


# ----------------------------------------------------------------- labels ---


def test_an_action_gets_its_label_phase_and_tags() -> None:
    fly = _labelled().vertex("a1")

    assert fly.operator == Operator(
        label="Flying to survey_point", phase="Transit", kind="motion", target="survey_point"
    )


def test_the_node_name_and_type_stay() -> None:
    fly = _labelled().vertex("a1")

    assert (fly.label, fly.type, fly.ports) == ("FlyTo", "FlyTo", {"goal": "{survey_point}"})


def test_the_short_form_is_a_label() -> None:
    assert _labelled().vertex("a3").operator == Operator(label="Landing")


def test_an_action_without_an_entry_has_no_operator_data() -> None:
    graph = _labelled("<Sequence><Arm/><Land/></Sequence>", MODEL)

    assert graph.vertex("a1").operator is None
    assert graph.vertex("start").operator is None


def test_an_entry_reads_differently_inside_a_subtree() -> None:
    home = _labelled().vertex("a2")

    assert home.subtrees == ("Home",)
    # The override replaces what it gives and keeps the rest.
    assert home.operator == Operator(
        label="Flying home", phase="Return", kind="motion", target="base"
    )


def test_the_innermost_subtree_wins() -> None:
    entry = OntologyEntry(
        label="outside",
        within={"Outer": OntologyEntry(label="outer"), "Inner": OntologyEntry(label="inner")},
    )

    assert entry.resolve(("Outer", "Inner")).label == "inner"
    assert entry.resolve(("Outer", "Other")).label == "outer"
    assert entry.resolve(("Other",)).label == "outside"


def test_a_condition_gets_a_label_for_each_polarity() -> None:
    graph = _labelled()

    holds, fails = (edge.guard.literals[0] for edge in graph.outgoing("start"))
    assert (str(holds), holds.operator_label) == ("IsBatteryOK", "battery OK")
    assert (str(fails), fails.operator_label) == ("not IsBatteryOK", "battery low")
    assert holds.condition.key == "IsBatteryOK()"


def test_a_condition_without_a_negated_label_reads_not_label() -> None:
    graph = _labelled(ontology={"conditions": {"IsBatteryOK": "battery OK"}})

    fails = graph.outgoing("start")[1].guard.literals[0]
    assert fails.operator_label == "not battery OK"


def test_a_condition_without_an_entry_has_no_operator_label() -> None:
    graph = _labelled("<Sequence><IsNear/><Land/></Sequence>", MODEL)

    assert [lit.operator_label for e in graph.edges for lit in e.guard.literals] == [None, None]


def test_a_condition_label_can_use_ports_and_subtrees() -> None:
    graph = _labelled(
        '<Sequence><IsNear to="{goal}"/><SubTreePlus ID="Home"/></Sequence>',
        '<BehaviorTree ID="Home"><Sequence><IsNear to="base"/><Land/></Sequence></BehaviorTree>'
        + MODEL,
        {
            "conditions": {
                "IsNear": {
                    "label": "near {to}",
                    "negated": "far from {to}",
                    "in": {"Home": {"label": "back at {to}"}},
                }
            }
        },
    )

    labels = [lit.operator_label for lit in graph.outgoing("start")[0].guard.literals]
    assert labels == ["near goal", "back at base"]
    assert graph.outgoing("start")[2].guard.literals[0].operator_label == "far from goal"


def test_a_script_on_a_condition_node_does_not_get_its_label() -> None:
    xml = (
        '<root BTCPP_format="4"><BehaviorTree ID="Main"><Sequence>'
        '<IsBatteryOK _skipIf="docked"/><Land/>'
        "</Sequence></BehaviorTree>" + MODEL + "</root>"
    )
    config = _config()
    flat = flatten(parse_string(xml, config=config))

    graph = apply_ontology(build_graph(flat), flat, config.ontology)

    labels = {str(lit): lit.operator_label for e in graph.edges for lit in e.guard.literals}
    assert labels["docked"] is None
    assert labels["!docked"] is None
    assert labels["IsBatteryOK"] == "battery OK"


def test_an_empty_ontology_changes_nothing() -> None:
    flat = flatten(parse_string(tree_xml(MISSION, extra=HOME + MODEL)))
    graph = build_graph(flat)

    assert apply_ontology(graph, flat, Ontology()) is graph


# -------------------------------------------------------------- templates ---


@pytest.mark.parametrize(
    ("template", "ports", "text"),
    [
        ("Flying to {goal}", {"goal": "wp1"}, "Flying to wp1"),
        ("Flying to {goal}", {"goal": " {target} "}, "Flying to target"),
        ("{a} then {a} and {b-c.d}", {"a": "x", "b-c.d": "y"}, "x then x and y"),
        ("Waiting {duration|a moment}", {}, "Waiting a moment"),
        ("Waiting {duration|a moment}", {"duration": "5"}, "Waiting 5"),
        ("Empty fallback{unit|}", {}, "Empty fallback"),
        ("Set {{mode}} to {mode}", {"mode": "auto"}, "Set {mode} to auto"),
        ("No ports", {"goal": "wp1"}, "No ports"),
        ("{goal}", {"goal": "{}"}, "{}"),
    ],
)
def test_templates(template: str, ports: dict[str, str], text: str) -> None:
    assert render_template(template, ports) == (text, ())


def test_a_template_names_the_ports_it_misses() -> None:
    assert render_template("{a} {b} {a} {c|x}", {}) == ("{a} {b} {a} x", ("a", "b"))


def test_a_missing_port_drops_the_label_and_says_so() -> None:
    graph = _labelled('<Sequence><FlyTo name="Leg" target="{wp}"/></Sequence>', MODEL)

    fly = graph.vertex("a1")
    # The phase and the kind do not depend on the port, so they stay.
    assert fly.operator == Operator(phase="Transit", kind="motion")
    missing = [d for d in graph.diagnostics if d.code == "ontology-missing-port"]
    assert [d.message for d in missing] == [
        (
            'FlyTo "Leg": the operator label "Flying to {goal}" needs the port \'goal\', '
            "which this node does not set; the label is left out"
        ),
        (
            'FlyTo "Leg": the operator target "{goal}" needs the port \'goal\', '
            "which this node does not set; the target is left out"
        ),
    ]
    assert missing[0].severity is Severity.WARNING
    assert missing[0].node_type == "FlyTo"
    assert str(missing[0].location) == "t.xml:1"
    assert to_text(graph, labels="operator").startswith("START --> Leg\n")


def test_a_condition_with_a_missing_port_keeps_its_own_name() -> None:
    graph = _labelled(
        "<Sequence><IsNear/><Land/></Sequence>",
        MODEL,
        {"conditions": {"IsNear": {"label": "near {to} and {of}", "negated": "far"}}},
    )

    holds, fails = (edge.guard.literals[0] for edge in graph.outgoing("start"))
    assert (holds.operator_label, fails.operator_label) == (None, None)
    # One warning, however many edges check the condition.
    assert _codes(graph).count("ontology-missing-port") == 1
    assert "needs the ports 'to', 'of'" in graph.diagnostics[0].message


# ------------------------------------------------------------ diagnostics ---


def test_entries_that_match_no_node_are_one_info_line() -> None:
    graph = _labelled(
        "<Land/>",
        MODEL,
        {
            "actions": {"Land": "Landing", "Hover": "Holding position", "Arm": "Arming"},
            "conditions": {"IsBatteryOK": "battery OK"},
        },
    )

    (unused,) = graph.diagnostics
    assert unused.code == "ontology-unused"
    assert unused.severity is Severity.INFO
    assert unused.message == (
        "ontology: 3 entries match no node in this tree: Arm, Hover, IsBatteryOK"
    )


def test_one_unused_entry_and_a_long_list() -> None:
    one = _labelled("<Land/>", MODEL, {"actions": {"Hover": "Holding"}})
    many = _labelled("<Land/>", MODEL, {"actions": {f"N{i:02}": "x" for i in range(12)}})

    assert one.diagnostics[0].message == ("ontology: 1 entry matches no node in this tree: Hover")
    assert many.diagnostics[0].message.endswith(
        ": " + ", ".join(f"N{i:02}" for i in range(10)) + " and 2 more"
    )


def test_a_fully_used_ontology_reports_nothing() -> None:
    assert _labelled().diagnostics == ()


def test_an_entry_for_the_other_kind_of_node_is_reported() -> None:
    graph = _labelled(
        "<Sequence><IsBatteryOK/><Land/><AlwaysSuccess/></Sequence>",
        MODEL,
        {
            "actions": {"IsBatteryOK": "Checking the battery", "AlwaysSuccess": "Nothing"},
            "conditions": {"Land": "landed"},
        },
    )

    assert [(d.code, d.severity, d.node_type) for d in graph.diagnostics] == [
        ("ontology-kind-mismatch", Severity.WARNING, "IsBatteryOK"),
        ("ontology-kind-mismatch", Severity.WARNING, "AlwaysSuccess"),
        ("ontology-kind-mismatch", Severity.WARNING, "Land"),
    ]
    assert [d.message for d in graph.diagnostics] == [
        (
            "IsBatteryOK: listed under ontology.actions, but in this tree it is a condition; "
            "its entry is not used"
        ),
        (
            "AlwaysSuccess: listed under ontology.actions, but in this tree it is not drawn "
            "as an action; its entry is not used"
        ),
        (
            "Land: listed under ontology.conditions, but in this tree it is not a condition; "
            "its entry is not used"
        ),
    ]
    assert graph.vertex("a1").operator is None


# ----------------------------------------------------------------- config ---


def test_load_an_ontology_from_yaml(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text(
        "ontology:\n"
        "  phases: [Transit, Land]\n"
        "  actions:\n"
        "    ComputePathToPose: Planning a route\n"
        "    FlyTo:\n"
        '      label: "Flying to {goal}"\n'
        "      phase: Transit\n"
        "      in:\n"
        "        Home: {phase: Land}\n"
        "  conditions:\n"
        "    IsBatteryOK: {label: battery OK, negated: battery low}\n"
    )

    assert load_config(path).ontology == Ontology(
        actions={
            "ComputePathToPose": OntologyEntry(label="Planning a route"),
            "FlyTo": OntologyEntry(
                label="Flying to {goal}",
                phase="Transit",
                within={"Home": OntologyEntry(phase="Land")},
            ),
        },
        conditions={"IsBatteryOK": OntologyEntry(label="battery OK", negated="battery low")},
        phases=("Transit", "Land"),
    )


def test_a_config_without_an_ontology_has_an_empty_one() -> None:
    assert not Config().ontology
    assert not config_from_dict({"ontology": None}).ontology
    assert not config_from_dict({"ontology": {"phases": ["Transit"]}}).ontology
    assert config_from_dict({"ontology": {"actions": {"A": "a"}}}).ontology


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (["A"], "config: 'ontology' must be a mapping with 'actions', 'conditions' or 'phases'"),
        ({"action": {}}, "config: ontology: unknown key(s): action"),
        ({"phases": "Transit"}, "config: 'ontology.phases' must be a list of phase names"),
        ({"phases": [1]}, "config: 'ontology.phases' must be a list of phase names"),
        (
            {"actions": ["A"]},
            "config: 'ontology.actions' must map node types to a label or a mapping",
        ),
        (
            {"conditions": {1: "x"}},
            "config: 'ontology.conditions' must map node types to a label or a mapping",
        ),
        (
            {"actions": {"A": 3}},
            (
                "config: ontology.actions.A: give a label, or a mapping with "
                "'label', 'phase', 'kind', 'target', 'in'"
            ),
        ),
        (
            {"actions": {"A": {}}},
            (
                "config: ontology.actions.A: give a label, or a mapping with "
                "'label', 'phase', 'kind', 'target', 'in'"
            ),
        ),
        (
            {"actions": {"A": {"labl": "x"}}},
            (
                "config: ontology.actions.A: unknown key(s): labl; "
                "expected 'label', 'phase', 'kind', 'target', 'in'"
            ),
        ),
        (
            {"actions": {"A": {"negated": "x"}}},
            (
                "config: ontology.actions.A: unknown key(s): negated; "
                "expected 'label', 'phase', 'kind', 'target', 'in'"
            ),
        ),
        (
            {"conditions": {"C": {"label": "c", "phase": "Transit"}}},
            (
                "config: ontology.conditions.C: unknown key(s): phase; "
                "expected 'label', 'negated', 'in'"
            ),
        ),
        (
            {"actions": {"A": {"label": True}}},
            "config: ontology.actions.A: 'label' must be a non-empty string",
        ),
        (
            {"actions": {"A": {"phase": ""}}},
            "config: ontology.actions.A: 'phase' must be a non-empty string",
        ),
        (
            {"conditions": {"C": {"negated": "no"}}},
            "config: ontology.conditions.C: a condition needs a 'label'",
        ),
        (
            {"actions": {"A": {"label": "a", "in": ["Home"]}}},
            "config: ontology.actions.A: 'in' must map subtree IDs to overrides",
        ),
        (
            {"actions": {"A": {"label": "a", "in": {"Home": {"in": {}}}}}},
            (
                "config: ontology.actions.A.in.Home: unknown key(s): in; "
                "expected 'label', 'phase', 'kind', 'target'"
            ),
        ),
        (
            {"actions": {"A": {"label": "a", "in": {"Home": {"kind": 1}}}}},
            "config: ontology.actions.A.in.Home: 'kind' must be a non-empty string",
        ),
        (
            {"actions": {"A": "a"}, "conditions": {"A": "a"}},
            "config: ontology: listed as both an action and a condition: A",
        ),
        (
            {"phases": ["Transit"], "actions": {"A": {"phase": "Transt"}}},
            "config: ontology.actions.A: unknown phase 'Transt'; ontology.phases lists: Transit",
        ),
        (
            {"phases": ["Transit"], "actions": {"A": {"in": {"Home": {"phase": "Land"}}}}},
            (
                "config: ontology.actions.A.in.Home: unknown phase 'Land'; "
                "ontology.phases lists: Transit"
            ),
        ),
        (
            {"actions": {"A": "Flying to {goal"}},
            (
                "config: ontology.actions.A: 'label' is not a valid template: 'Flying to {goal'; "
                "write a port as {port} or {port|fallback}, and a literal brace as {{ or }}"
            ),
        ),
        (
            {"actions": {"A": {"target": "{}"}}},
            (
                "config: ontology.actions.A: 'target' is not a valid template: '{}'; "
                "write a port as {port} or {port|fallback}, and a literal brace as {{ or }}"
            ),
        ),
        (
            {"conditions": {"C": {"label": "c", "negated": "}"}}},
            (
                "config: ontology.conditions.C: 'negated' is not a valid template: '}'; "
                "write a port as {port} or {port|fallback}, and a literal brace as {{ or }}"
            ),
        ),
    ],
)
def test_invalid_ontologies(data: object, message: str) -> None:
    with pytest.raises(ConfigError) as error:
        config_from_dict({"ontology": data})

    assert str(error.value) == message


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (
            {"bookkeeping": ["Log"], "ontology": {"actions": {"Log": "Logging"}}},
            "ontology.actions.Log: Log is listed under bookkeeping, so it is never shown",
        ),
        (
            {"nodes": {"Keep": "retry"}, "ontology": {"conditions": {"Keep": "kept"}}},
            (
                "ontology.conditions.Keep: Keep is listed under nodes, "
                "so it is a control or a decorator"
            ),
        ),
        (
            {"conditions": ["IsOK"], "ontology": {"actions": {"IsOK": "Checking"}}},
            (
                "ontology.actions.IsOK: IsOK is listed under conditions; "
                "describe it under ontology.conditions"
            ),
        ),
        (
            {"actions": ["Probe"], "ontology": {"conditions": {"Probe": "probed"}}},
            (
                "ontology.conditions.Probe: Probe is listed under actions; "
                "describe it under ontology.actions"
            ),
        ),
    ],
)
def test_an_entry_must_agree_with_the_rest_of_the_config(data: object, message: str) -> None:
    with pytest.raises(ConfigError) as error:
        config_from_dict(data)

    assert str(error.value) == message


def test_an_ontology_built_in_python_is_checked_too() -> None:
    with pytest.raises(ConfigError, match=r"ontology\.actions\.A: 'label' is not a valid"):
        Ontology(actions={"A": OntologyEntry(label="{")})


def test_ontology_types_are_not_taken_as_declared_node_types() -> None:
    assert _config().declared == frozenset()


# -------------------------------------------------------------- rendering ---


def test_renderers_show_node_names_unless_asked() -> None:
    graph = _labelled()

    assert to_text(graph) == to_text(graph, labels="node")
    assert to_text(graph) == (
        "START --[IsBatteryOK]--> FlyTo#1\n"
        "START --[not IsBatteryOK]--> FAILURE\n"
        "FlyTo#1 --[success]--> FlyTo#2\n"
        "FlyTo#1 --[failure]--> FAILURE\n"
        "FlyTo#2 --[success]--> Land\n"
        "FlyTo#2 --[failure]--> FAILURE\n"
        "Land --[success]--> SUCCESS\n"
        "Land --[failure]--> FAILURE\n"
    )
    assert '"Flying' not in to_mermaid(graph) + to_dot(graph)


def test_text_with_operator_labels() -> None:
    assert to_text(_labelled(), labels=beehave.Labels.OPERATOR) == (
        "START --[battery OK]--> Flying to survey_point\n"
        "START --[battery low]--> FAILURE\n"
        "Flying to survey_point --[success]--> Flying home\n"
        "Flying to survey_point --[failure]--> FAILURE\n"
        "Flying home --[success]--> Landing\n"
        "Flying home --[failure]--> FAILURE\n"
        "Landing --[success]--> SUCCESS\n"
        "Landing --[failure]--> FAILURE\n"
    )


def test_operator_labels_fall_back_to_node_names() -> None:
    graph = _labelled(
        "<Sequence><IsNear/><Arm/><Land/></Sequence>", MODEL, {"actions": {"Land": "Landing"}}
    )

    assert to_text(graph, labels="operator") == (
        "START --[IsNear]--> Arm\n"
        "START --[not IsNear]--> FAILURE\n"
        "Arm --[success]--> Landing\n"
        "Arm --[failure]--> FAILURE\n"
        "Landing --[success]--> SUCCESS\n"
        "Landing --[failure]--> FAILURE\n"
    )


def test_actions_that_share_an_operator_label_are_numbered() -> None:
    graph = _labelled(
        '<Sequence><RetryUntilSuccessful num_attempts="2"><Hover/></RetryUntilSuccessful>'
        "<Loiter/></Sequence>",
        MODEL,
        {"actions": {"Hover": "Holding position", "Loiter": "Holding position"}},
    )

    text = to_text(graph, labels="operator")
    assert "Holding position#1 --[success]--> Holding position#2\n" in text
    assert text.endswith("notes:\n  Holding position#1: retry ×2\n")
    assert "Hover --[success]--> Loiter\n" in to_text(graph)


def test_mermaid_with_operator_labels() -> None:
    mermaid = to_mermaid(_labelled(), labels="operator")

    assert '    a1["Flying to survey_point"]\n' in mermaid
    assert '    start -->|"battery OK"| a1\n' in mermaid
    assert '    start -->|"battery low"| failure\n' in mermaid
    assert '    start(("START"))\n' in mermaid


def test_dot_with_operator_labels() -> None:
    dot = to_dot(_labelled(), labels="operator")

    assert '"a2" [label="Flying home", shape=box];' in dot
    assert '"start" -> "a1" [label="battery OK", ' in dot


def test_json_always_carries_both_names() -> None:
    graph = _labelled()

    data = json.loads(to_json(graph))
    assert to_json(graph, labels="operator") == to_json(graph)
    fly = data["nodes"][1]
    assert (fly["label"], fly["type"]) == ("FlyTo", "FlyTo")
    assert fly["operator"] == {
        "label": "Flying to survey_point",
        "phase": "Transit",
        "kind": "motion",
        "target": "survey_point",
    }
    assert data["nodes"][3]["operator"] == {
        "label": "Landing",
        "phase": None,
        "kind": None,
        "target": None,
    }
    assert "operator" not in data["nodes"][0]
    terms = [edge["guard"][0][0] for edge in data["edges"][:2]]
    assert [(t["condition"], t["holds"], t["operator_label"]) for t in terms] == [
        ("IsBatteryOK", True, "battery OK"),
        ("IsBatteryOK", False, "battery low"),
    ]


def test_json_without_an_ontology_has_empty_operator_fields() -> None:
    flat = flatten(parse_string(tree_xml(MISSION, extra=HOME + MODEL)))

    data = json.loads(to_json(build_graph(flat)))

    assert data["nodes"][1]["operator"] is None
    assert data["edges"][0]["guard"][0][0]["operator_label"] is None


def test_an_unknown_label_mode_is_refused() -> None:
    graph = _labelled()

    for render in (to_text, to_mermaid, to_dot, to_json):
        with pytest.raises(ValueError, match="pilot"):
            render(graph, labels="pilot")


# ------------------------------------------------------- hashes and diffs ---


def test_labels_do_not_change_the_graph_hash_or_equality() -> None:
    flat = flatten(parse_string(tree_xml(MISSION, extra=HOME + MODEL), source="t.xml"))
    plain = build_graph(flat)

    labelled = apply_ontology(plain, flat, _config().ontology)

    assert labelled.vertex("a1").operator is not None
    assert beehave.graph_hash(labelled) == beehave.graph_hash(plain)
    assert labelled.tree_hash == plain.tree_hash
    assert labelled == plain


def test_diff_ignores_labels() -> None:
    flat = flatten(parse_string(tree_xml(MISSION, extra=HOME + MODEL), source="t.xml"))
    plain = build_graph(flat)
    labelled = apply_ontology(plain, flat, _config().ontology)
    relabelled = apply_ontology(
        plain,
        flat,
        _config(
            {
                "actions": {"FlyTo": {"label": "Moving", "phase": "Search"}},
                "conditions": {"IsBatteryOK": "enough battery"},
            }
        ).ontology,
    )

    for old, new in ((plain, labelled), (labelled, relabelled)):
        diff = beehave.diff_graphs(old, new)
        assert not diff.changed
        assert "Flying" not in diff.to_json() + diff.to_text()


# ------------------------------------------------------- coverage and API ---


def test_coverage_counts_labelled_actions_and_conditions() -> None:
    config = _config()
    xml = tree_xml(
        '<Sequence><IsBatteryOK/><IsNear/><Arm/><FlyTo goal="a"/><FlyTo/><Land/>'
        '<ScriptCondition code="ready"/><Hover/></Sequence>',
        extra=MODEL,
    )
    flat = flatten(parse_string(xml.replace("<root", '<root BTCPP_format="4"'), config=config))
    graph = apply_ontology(build_graph(flat), flat, config.ontology)

    coverage = ontology_coverage(flat, graph)

    assert (coverage.actions, coverage.labelled_actions) == (5, 2)
    # The FlyTo without its port has no label, so the type is listed.
    assert coverage.unlabelled_actions == ("Arm", "FlyTo", "Hover")
    # The script is not a custom condition: it already reads as an expression.
    assert (coverage.conditions, coverage.labelled_conditions) == (2, 1)
    assert coverage.unlabelled_conditions == ("IsNear",)


def _write(tmp_path: Path, ontology: Any = None) -> tuple[str, str]:
    tree = tmp_path / "mission.xml"
    tree.write_text(tree_xml(MISSION, extra=HOME + MODEL), encoding="utf-8")
    config = tmp_path / "beehave.yaml"
    config.write_text(json.dumps({"ontology": ONTOLOGY if ontology is None else ontology}))
    return str(tree), str(config)


def test_analyze_applies_the_ontology(tmp_path: Path) -> None:
    tree, config = _write(tmp_path)

    result = beehave.analyze(tree, config=load_config(config))

    assert result.ontology is not None
    assert result.graph.vertex("a3").operator == Operator(label="Landing")
    assert result.stats.ontology == beehave.OntologyCoverage(
        actions=3,
        labelled_actions=3,
        conditions=1,
        labelled_conditions=1,
        unlabelled_actions=(),
        unlabelled_conditions=(),
    )


def test_analyze_without_an_ontology_reports_no_coverage(tmp_path: Path) -> None:
    tree, _ = _write(tmp_path)

    result = beehave.analyze(tree, config=Config())

    assert result.ontology is None
    assert result.stats.ontology is None
    assert result.stats.to_dict()["ontology"] is None
    assert "labelled" not in result.stats.to_text()


def test_stats_show_the_coverage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree, config = _write(tmp_path, {"actions": {"Land": "Landing"}})

    assert main(["stats", tree, "-c", config]) == 0
    text = capsys.readouterr().out
    assert main(["stats", tree, "-c", config, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)

    assert text.endswith(
        "labelled       1 of 3 actions, 0 of 1 conditions\nunlabelled     FlyTo, IsBatteryOK\n"
    )
    assert data["ontology"] == {
        "actions": 3,
        "labelled_actions": 1,
        "conditions": 1,
        "labelled_conditions": 0,
        "unlabelled_actions": ["FlyTo"],
        "unlabelled_conditions": ["IsBatteryOK"],
    }


def test_stats_with_full_coverage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree, config = _write(tmp_path)

    assert main(["stats", tree, "-c", config]) == 0

    assert capsys.readouterr().out.endswith(
        "labelled       3 of 3 actions, 1 of 1 conditions\nunlabelled     none\n"
    )


# -------------------------------------------------------------------- CLI ---


def test_cli_shows_operator_labels_on_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree, config = _write(tmp_path)

    assert main(["graph", tree, "-c", config]) == 0
    default = capsys.readouterr()
    assert main(["graph", tree, "-c", config, "--labels", "operator"]) == 0
    operator = capsys.readouterr()

    assert default.out.startswith("START --[IsBatteryOK]--> FlyTo#1\n")
    assert operator.out.startswith("START --[battery OK]--> Flying to survey_point\n")
    assert default.err == operator.err == ""


@pytest.mark.parametrize("fmt", ["mermaid", "dot"])
def test_cli_labels_apply_to_every_drawing(
    fmt: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree, config = _write(tmp_path)

    assert main(["graph", tree, "-c", config, "-f", fmt, "--labels", "operator"]) == 0

    assert "Flying home" in capsys.readouterr().out


def test_cli_json_and_hash_do_not_depend_on_labels(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree, config = _write(tmp_path)
    outputs = []
    for extra in ([], ["--labels", "operator"]):
        assert main(["graph", tree, "-c", config, "-f", "json", *extra]) == 0
        outputs.append(capsys.readouterr().out)
    assert main(["graph", tree, "--print-hash"]) == 0
    without_ontology = capsys.readouterr().out
    assert main(["graph", tree, "-c", config, "--print-hash"]) == 0

    assert outputs[0] == outputs[1]
    assert capsys.readouterr().out == without_ontology


def test_cli_refuses_an_unknown_label_mode(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["graph", "mission.xml", "--labels", "pilot"])

    assert exit_info.value.code == 2
    assert "--labels" in capsys.readouterr().err


def test_cli_prints_ontology_diagnostics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree, config = _write(tmp_path, {"actions": {"Hover": "Holding", "Land": "At {pad}"}})

    assert main(["graph", tree, "-c", config, "--labels", "operator"]) == 0

    captured = capsys.readouterr()
    assert "Land --[failure]--> FAILURE\n" in captured.out
    assert "warning: Land: the operator label" in captured.err
    assert "[ontology-missing-port]" in captured.err
    assert (
        "beehave: info: ontology: 1 entry matches no node in this tree: Hover "
        "[ontology-unused]\n" in captured.err
    )


def test_cli_reports_a_bad_ontology(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree, config = _write(tmp_path, {"actions": {"Land": {"labl": "x"}}})

    assert main(["graph", tree, "-c", config]) == 1

    assert "ontology.actions.Land: unknown key(s): labl" in capsys.readouterr().err


# ------------------------------------------------------ simplified guards ---

CHECKS = (
    '<TreeNodesModel><Condition ID="IsBatteryOK"/><Condition ID="IsGpsOK"/>'
    '<Condition ID="IsNear"/></TreeNodesModel>'
)
# A failed Fly tries again when both checks hold, and lands otherwise: two ways to Land.
FORMULA = "<Fallback><Fly/><Sequence><IsBatteryOK/><IsGpsOK/><Retry/></Sequence><Land/></Fallback>"
# The script writes to the blackboard, so the second IsBatteryOK is another check.
REPEATED = (
    "<Fallback><Sequence>"
    '<IsBatteryOK/><Script code="x:=1"/><IsBatteryOK/><IsGpsOK/><Fly/>'
    "</Sequence><Land/></Fallback>"
)
GUARDS = {
    "actions": {"Land": "Landing"},
    "conditions": {
        "IsBatteryOK": {"label": "battery OK", "negated": "battery low"},
        "IsGpsOK": "GPS OK",
    },
}


def _checked(body: str = FORMULA, ontology: Any = None) -> tuple[FlatTree, ActionGraph, Ontology]:
    """The flattened tree, its raw graph and the ontology, for a v4 tree."""
    config = _config(GUARDS if ontology is None else ontology)
    xml = f'<root BTCPP_format="4"><BehaviorTree ID="Main">{body}</BehaviorTree>{CHECKS}</root>'
    flat = flatten(parse_string(xml, config=config, source="t.xml"))
    return flat, build_graph(flat), config.ontology


def _simplified(body: str = FORMULA, ontology: Any = None) -> ActionGraph:
    flat, raw, labels = _checked(body, ontology)
    return apply_ontology(simplify_guards(raw), flat, labels)


def _operator_labels(graph: ActionGraph) -> list[list[list[str | None]]]:
    """The operator label of every term, by edge and alternative, for guarded edges."""
    return [
        [[lit.operator_label for lit in alternative] for alternative in edge.guard.alternatives]
        for edge in graph.edges
        if edge.guard
    ]


def test_every_literal_of_every_alternative_is_labelled() -> None:
    graph = _simplified()

    to_land = next(e for e in graph.outgoing("a1") if len(e.guard.alternatives) > 1)
    assert [[str(lit) for lit in alt] for alt in to_land.guard.alternatives] == [
        ["not IsBatteryOK"],
        ["not IsGpsOK"],
    ]
    assert _operator_labels(graph) == [
        [["battery OK", "GPS OK"]],
        [["battery low"], ["not GPS OK"]],
    ]
    assert all(lit.operator_label for e in graph.edges for lit in e.guard.literals)


def test_text_writes_the_simplified_formula_in_operator_words() -> None:
    graph = _simplified()

    assert to_text(graph, labels="operator") == (
        "START --> Fly\n"
        "Fly --[success]--> SUCCESS\n"
        "Fly --[failure and battery OK and GPS OK]--> Retry\n"
        "Fly --[failure and (battery low or not GPS OK)]--> Landing\n"
        "Retry --[success]--> SUCCESS\n"
        "Retry --[failure]--> Landing\n"
        "Landing --[success]--> SUCCESS\n"
        "Landing --[failure]--> FAILURE\n"
    )
    assert "Fly --[failure and (not IsBatteryOK or not IsGpsOK)]--> Land\n" in to_text(graph)


def test_mermaid_and_dot_write_the_simplified_formula_in_operator_words() -> None:
    graph = _simplified()

    assert '    a1 -.->|"failure and (battery low or not GPS OK)"| a3\n' in to_mermaid(
        graph, labels="operator"
    )
    assert '"a1" -> "a3" [label="failure and (battery low or not GPS OK)", ' in to_dot(
        graph, labels="operator"
    )
    assert "failure and (not IsBatteryOK or not IsGpsOK)" in to_mermaid(graph)
    assert "failure and (not IsBatteryOK or not IsGpsOK)" in to_dot(graph)


def test_a_formula_mixes_labels_and_node_names_term_by_term() -> None:
    body = FORMULA.replace("<IsGpsOK/>", "<IsNear/><IsGpsOK/>")

    text = to_text(_simplified(body), labels="operator")

    assert "Fly --[failure and battery OK and IsNear and GPS OK]--> Retry\n" in text
    assert "Fly --[failure and (battery low or not IsNear or not GPS OK)]--> Landing\n" in text


def test_an_alternative_of_several_terms_keeps_its_parentheses() -> None:
    literals = {
        name: Literal(Condition(f"{name}()", name, operator_label=label))
        for name, label in (("A", "armed"), ("B", "battery OK"), ("C", None))
    }
    guard = Guard(((literals["A"],), (literals["B"].negate(), literals["C"])))
    edge = Edge("a1", "failure", Outcome.FAILURE, guard)

    assert edge_label(edge) == "failure and (A or (not B and C))"
    assert edge_label(edge, "operator") == "failure and (armed or (not battery OK and C))"
    assert edge_label(replace(edge, outcome=None), "operator") == (
        "armed or (not battery OK and C)"
    )
    assert guard.format(lambda lit: lit.condition.key) == "A() or (B() and C())"
    assert guard.format() == str(guard)
    assert Guard().format(lambda lit: "never asked") == ""


def test_json_has_an_operator_label_on_every_term() -> None:
    data = json.loads(to_json(_simplified()))

    assert (data["version"], data["guards"]) == (3, "simplified")
    guards = [
        [[(t["condition"], t["holds"], t["operator_label"]) for t in alt] for alt in e["guard"]]
        for e in data["edges"]
        if e["guard"]
    ]
    assert guards == [
        [[("IsBatteryOK", True, "battery OK"), ("IsGpsOK", True, "GPS OK")]],
        [[("IsBatteryOK", False, "battery low")], [("IsGpsOK", False, "not GPS OK")]],
    ]
    assert all("operator_label" in t for e in data["edges"] for alt in e["guard"] for t in alt)


@pytest.mark.parametrize("body", [FORMULA, REPEATED])
def test_labels_survive_simplification(body: str) -> None:
    flat, raw, ontology = _checked(body)

    before = simplify_guards(apply_ontology(raw, flat, ontology))
    after = apply_ontology(simplify_guards(raw), flat, ontology)

    assert before.simplified
    assert _operator_labels(before) == _operator_labels(after)
    assert all(lit.operator_label for e in before.edges for lit in e.guard.literals)
    assert to_json(before) == to_json(after)
    assert to_text(before, labels="operator") == to_text(after, labels="operator")


def test_merging_edges_keeps_each_label_with_its_condition() -> None:
    flat, raw, ontology = _checked()

    merged = simplify_guards(apply_ontology(raw, flat, ontology))

    assert len(merged.edges) < len(raw.edges)
    expected = {
        ("IsBatteryOK()", True): "battery OK",
        ("IsBatteryOK()", False): "battery low",
        ("IsGpsOK()", True): "GPS OK",
        ("IsGpsOK()", False): "not GPS OK",
    }
    found = {
        (lit.condition.key, lit.positive): lit.operator_label
        for edge in merged.edges
        for lit in edge.guard.literals
    }
    assert found == expected


def test_a_merged_check_keeps_the_label_of_the_first_node_that_makes_it() -> None:
    # The same check at two nodes that read differently: outside and inside Home.
    body = (
        "<Fallback><Fly/><Sequence><IsGpsOK/><IsNear/><Retry/></Sequence>"
        '<SubTree ID="Home"/></Fallback>'
    )
    home = '<BehaviorTree ID="Home"><Sequence><IsNear/><Land/></Sequence></BehaviorTree>'
    config = _config(
        {"conditions": {"IsNear": {"label": "near", "in": {"Home": {"label": "at home"}}}}}
    )
    xml = (
        '<root BTCPP_format="4" main_tree_to_execute="Main">'
        f'<BehaviorTree ID="Main">{body}</BehaviorTree>{home}{CHECKS}</root>'
    )
    flat = flatten(parse_string(xml, config=config))
    raw = build_graph(flat)

    after = apply_ontology(simplify_guards(raw), flat, config.ontology)
    before = simplify_guards(apply_ontology(raw, flat, config.ontology))

    text = to_text(after, labels="operator")
    # Two ways to FAILURE become one: its check is the one the outer node made first.
    assert "Fly --[failure and not near]--> FAILURE\n" in text
    assert "Fly --[failure and not IsGpsOK and at home]--> Land\n" in text
    assert to_text(before, labels="operator") == text
    assert to_json(before) == to_json(after)


@pytest.mark.parametrize("simplify", [False, True])
def test_one_condition_at_two_epochs_has_one_label(simplify: bool) -> None:
    flat, raw, ontology = _checked(REPEATED)
    plain = simplify_guards(raw) if simplify else raw

    labelled = apply_ontology(plain, flat, ontology)

    battery = {
        (lit.condition.epoch, lit.positive): lit.operator_label
        for edge in labelled.edges
        for lit in edge.guard.literals
        if lit.condition.key == "IsBatteryOK()"
    }
    assert battery == {
        (0, True): "battery OK",
        (1, True): "battery OK",
        (0, False): "battery low",
        (1, False): "battery low",
    }
    # The annotation moves no check to another epoch: the guards are the same checks.
    epochs = [[lit.condition.epoch for lit in e.guard.literals] for e in labelled.edges]
    assert epochs == [[lit.condition.epoch for lit in e.guard.literals] for e in plain.edges]
    assert labelled == plain
    assert beehave.graph_hash(labelled) == beehave.graph_hash(plain)


@pytest.mark.parametrize("simplify", [False, True])
def test_one_node_checked_at_two_epochs_keeps_both_checks(simplify: bool) -> None:
    # IsBatteryOK is one node, read before the script on one way and after it on the other.
    body = (
        '<Sequence><Fallback><IsGpsOK/><Script code="x:=1"/></Fallback>'
        "<IsBatteryOK/><Land/></Sequence>"
    )
    flat, raw, ontology = _checked(body)
    plain = simplify_guards(raw) if simplify else raw

    labelled = apply_ontology(plain, flat, ontology)

    checks = {
        (lit.condition.epoch, lit.condition.node.path if lit.condition.node else None)
        for edge in plain.edges
        for lit in edge.guard.literals
        if lit.condition.key == "IsBatteryOK()"
    }
    assert checks == {(0, "Sequence/IsBatteryOK"), (1, "Sequence/IsBatteryOK")}
    assert labelled == plain
    assert beehave.graph_hash(labelled) == beehave.graph_hash(plain)
    assert to_text(labelled) == to_text(plain)
    battery = {
        (lit.condition.epoch, lit.operator_label)
        for edge in labelled.edges
        for lit in edge.guard.literals
        if lit.condition.key == "IsBatteryOK()"
    }
    assert battery == {(0, "battery OK"), (1, "battery OK"), (0, "battery low"), (1, "battery low")}
    assert to_json(simplify_guards(labelled)) == to_json(
        apply_ontology(simplify_guards(raw), flat, ontology)
    )


def test_a_condition_read_twice_is_written_once_in_operator_words() -> None:
    body = '<Sequence><IsBatteryOK/><Script code="x:=1"/><IsBatteryOK/><Land/></Sequence>'
    flat, raw, ontology = _checked(body)

    graph = apply_ontology(raw, flat, ontology)

    to_land = graph.outgoing("start")[0]
    assert [lit.condition.epoch for lit in to_land.guard.literals] == [0, 1]
    assert edge_label(to_land) == "IsBatteryOK"
    assert edge_label(to_land, "operator") == "battery OK"
    assert "START --[battery OK and battery low]--> FAILURE\n" in to_text(graph, labels="operator")


@pytest.mark.parametrize("body", [FORMULA, REPEATED])
@pytest.mark.parametrize("simplify", [False, True])
def test_labels_do_not_change_the_hash_or_equality_of_either_guard_form(
    body: str, simplify: bool
) -> None:
    flat, raw, ontology = _checked(body)
    plain = simplify_guards(raw) if simplify else raw

    labelled = apply_ontology(plain, flat, ontology)

    assert hashing.GRAPH_HASH_VERSION == 2
    assert any(lit.operator_label for e in labelled.edges for lit in e.guard.literals)
    assert labelled == plain
    assert labelled.edges == plain.edges
    assert labelled.simplified is simplify
    assert beehave.graph_hash(labelled) == beehave.graph_hash(plain)
    assert to_text(labelled) == to_text(plain)


def test_diff_ignores_labels_on_simplified_guards() -> None:
    flat, raw, ontology = _checked()
    plain = simplify_guards(raw)
    labelled = apply_ontology(plain, flat, ontology)
    other = _config({"conditions": {"IsBatteryOK": "enough battery", "IsGpsOK": "a fix"}})
    relabelled = apply_ontology(plain, flat, other.ontology)

    for old, new in ((plain, labelled), (labelled, relabelled), (relabelled, plain)):
        diff = beehave.diff_graphs(old, new)
        assert not diff.changed
        assert "battery low" not in diff.to_json() + diff.to_text() + diff.to_markdown()


def test_coverage_counts_the_conditions_of_every_alternative() -> None:
    flat, raw, ontology = _checked(FORMULA, {"conditions": {"IsGpsOK": "GPS OK"}})
    graph = apply_ontology(simplify_guards(raw), flat, ontology)

    coverage = ontology_coverage(flat, graph)

    assert (coverage.conditions, coverage.labelled_conditions) == (2, 1)
    assert coverage.unlabelled_conditions == ("IsBatteryOK",)
    assert coverage == ontology_coverage(flat, apply_ontology(raw, flat, ontology))


def _write_checked(tmp_path: Path, body: str = FORMULA) -> tuple[str, str]:
    tree = tmp_path / "checked.xml"
    tree.write_text(
        f'<root BTCPP_format="4"><BehaviorTree ID="Main">{body}</BehaviorTree>{CHECKS}</root>',
        encoding="utf-8",
    )
    config = tmp_path / "beehave.yaml"
    config.write_text(json.dumps({"ontology": GUARDS}))
    return str(tree), str(config)


def test_analyze_labels_the_simplified_and_the_raw_graph(tmp_path: Path) -> None:
    tree, path = _write_checked(tmp_path)
    config = load_config(path)

    simplified = beehave.analyze(tree, config=config)
    raw = beehave.analyze(tree, config=config, simplify=False)

    assert (simplified.graph.simplified, raw.graph.simplified) == (True, False)
    assert "Fly --[failure and (battery low or not GPS OK)]--> Landing\n" in to_text(
        simplified.graph, labels="operator"
    )
    assert _operator_labels(raw.graph) == [
        [["battery OK", "GPS OK"]],
        [["battery OK", "not GPS OK"]],
        [["battery low"]],
    ]
    assert simplified.stats.ontology == raw.stats.ontology
    assert simplified.stats.ontology is not None
    assert simplified.stats.ontology.labelled_conditions == 2
    # Simplifying a graph that analyze already labelled keeps the labels.
    assert to_json(simplify_guards(raw.graph)) == to_json(
        replace(simplified.graph, diagnostics=raw.graph.diagnostics)
    )


def test_cli_raw_guards_with_operator_labels(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree, config = _write_checked(tmp_path)

    assert main(["graph", tree, "-c", config, "--labels", "operator"]) == 0
    simplified = capsys.readouterr().out
    assert main(["graph", tree, "-c", config, "--labels", "operator", "--raw-guards"]) == 0
    raw = capsys.readouterr().out

    assert "Fly --[failure and (battery low or not GPS OK)]--> Landing\n" in simplified
    assert " or " not in raw
    assert (
        "Fly --[failure and battery OK and GPS OK]--> Retry\n"
        "Fly --[failure and battery OK and not GPS OK]--> Landing\n"
        "Fly --[failure and battery low]--> Landing\n"
    ) in raw


def test_cli_json_carries_labels_in_both_guard_modes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree, config = _write_checked(tmp_path)
    documents = {}
    for mode, extra in (("simplified", []), ("raw", ["--raw-guards"])):
        assert main(["graph", tree, "-c", config, "-f", "json", "-q", *extra]) == 0
        documents[mode] = json.loads(capsys.readouterr().out)

    for mode, data in documents.items():
        assert (data["version"], data["guards"]) == (3, mode)
        terms = [t for e in data["edges"] for alt in e["guard"] for t in alt]
        assert terms
        assert all(t["operator_label"] for t in terms)
    to_land = documents["simplified"]["edges"][3]["guard"]
    assert [[t["operator_label"] for t in alt] for alt in to_land] == [
        ["battery low"],
        ["not GPS OK"],
    ]


def test_cli_hash_and_diff_ignore_labels_in_both_guard_modes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree, config = _write_checked(tmp_path)

    for extra in ([], ["--raw-guards"]):
        assert main(["graph", tree, "--print-hash", "-q", *extra]) == 0
        without = capsys.readouterr().out
        assert main(["graph", tree, "-c", config, "--print-hash", "-q", *extra]) == 0
        assert capsys.readouterr().out == without
        assert main(["diff", tree, tree, "-c", config, "-q", *extra]) == 0
        assert "battery" not in capsys.readouterr().out


# --------------------------------------------------------------- examples ---

EXAMPLE_TREES = [
    "aerial/drone_mission",
    "mobile/navigate_to_goal",
    "manipulation/pick_and_place",
]


@pytest.mark.parametrize("example", EXAMPLE_TREES)
@pytest.mark.parametrize("suffix", [".xml", "_v4.xml"])
def test_the_examples_are_fully_labelled(example: str, suffix: str) -> None:
    config = load_config(EXAMPLES / "beehave.yaml")

    result = beehave.analyze(EXAMPLES / f"{example}{suffix}", config=config)

    coverage = result.stats.ontology
    assert coverage is not None
    assert (coverage.unlabelled_actions, coverage.unlabelled_conditions) == ((), ())
    assert all(
        v.operator and v.operator.phase in config.ontology.phases for v in result.graph.actions
    )
    assert {d.code for d in result.graph.diagnostics if d.code.startswith("ontology")} == {
        "ontology-unused"
    }


@pytest.mark.parametrize("example", EXAMPLE_TREES)
def test_the_py_trees_examples_are_fully_labelled(example: str) -> None:
    pytest.importorskip("py_trees")
    config = load_config(EXAMPLES / "beehave.yaml")
    root = beehave.load_py_trees(f"{EXAMPLES / example}.py:create_root")

    result = beehave.analyze_py_trees(root, config=config)

    coverage = result.stats.ontology
    assert coverage is not None
    assert (coverage.unlabelled_actions, coverage.unlabelled_conditions) == ((), ())
    assert "ontology-missing-port" not in {d.code for d in result.graph.diagnostics}


def test_the_drone_example_in_operator_words() -> None:
    config = load_config(EXAMPLES / "beehave.yaml")

    graph = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml", config=config).graph

    text = to_text(graph, labels="operator")
    assert text.startswith(
        "START --[battery critical]--> Emergency landing\n"
        "START --[battery not critical]--> Arming the motors\n"
    )
    assert "Taking off --[success and battery too low for the survey]--> Flying home\n" in text
    fly = graph.vertex("a4").operator
    assert fly == Operator(
        label="Flying to survey_point", phase="Transit", kind="motion", target="survey_point"
    )


# --------------------------------- loops, halted edges and parallel regions ---

HARD = (
    '<ReactiveFallback name="guarded">'
    "<IsBatteryOK/>"
    "<Sequence>"
    '<RetryUntilSuccessful num_attempts="3"><FlyTo goal="a"/></RetryUntilSuccessful>'
    '<Parallel name="scan_and_track" success_threshold="2" failure_threshold="1">'
    "<Scan/><Track/>"
    "</Parallel>"
    "</Sequence>"
    "</ReactiveFallback>"
)
HARD_ONTOLOGY = {
    "actions": {
        "FlyTo": {"label": "Flying to {goal}", "phase": "Transit"},
        "Scan": {"label": "Scanning", "phase": "Search"},
        "Parallel": {"label": "Searching", "kind": "sensing"},
    },
    "conditions": {"IsBatteryOK": {"label": "battery OK", "negated": "battery low"}},
}


def _hard(ontology: Any = None, body: str = HARD) -> tuple[FlatTree, ActionGraph]:
    config = _config(HARD_ONTOLOGY if ontology is None else ontology)
    flat = flatten(parse_string(tree_xml(body, extra=MODEL), config=config, source="t.xml"))
    return flat, apply_ontology(simplify_guards(build_graph(flat)), flat, config.ontology)


def test_a_halted_edge_reads_interrupted_because_in_operator_words() -> None:
    _, graph = _hard()
    text = to_text(graph, labels="operator")

    assert "Flying to a --[interrupted because battery OK]--> SUCCESS" in text
    assert "halted" not in text
    # The default view keeps the tree's words.
    assert "FlyTo --[halted and IsBatteryOK]--> SUCCESS" in to_text(graph)


def test_a_halted_edge_with_alternatives_keeps_its_formula() -> None:
    a, b = (Literal(Condition(name, name, operator_label=name.lower())) for name in "AB")
    edge = Edge("a1", "a2", Outcome.HALTED, Guard((((a,)), (b,))))

    assert edge_label(edge) == "halted and (A or B)"
    assert edge_label(edge, "operator") == "interrupted because (a or b)"
    assert edge_label(Edge("a1", "a2", Outcome.HALTED), "operator") == "interrupted"


def test_a_loop_count_keeps_its_words_in_both_views() -> None:
    _, graph = _hard()

    for labels in ("node", "operator"):
        text = to_text(graph, labels=labels)
        assert "failure and fewer than 3 attempts failed" in text
        assert "failure and 3 attempts failed" in text
    counts = [
        literal
        for edge in graph.edges
        for literal in edge.guard.literals
        if "attempts failed" in literal.condition.label
    ]
    assert counts
    assert all(literal.operator_label is None for literal in counts)


def test_a_region_is_labelled_by_the_entry_of_its_node_type() -> None:
    _, graph = _hard()
    region = graph.vertex("r1")

    assert (region.label, region.type) == ("scan_and_track", "Parallel")
    assert region.operator == Operator(label="Searching", kind="sensing")
    assert "ontology-kind-mismatch" not in _codes(graph)
    text = to_text(graph, labels="operator")
    assert "Flying to a --[success]--> Searching" in text
    assert "Searching --[branch 1]--> Scanning" in text
    assert "Scanning --[success]--> Searching: branch succeeded" in text
    assert "Track --[failure]--> Searching: branch failed" in text
    assert "Searching: succeeds when all 2 branches succeed" in text
    assert 'subgraph r1_region["Searching"]' in to_mermaid(graph, labels="operator")
    assert 'label="Searching"; style=' in to_dot(graph, labels="operator")
    assert 'subgraph r1_region["scan_and_track"]' in to_mermaid(graph)


def test_a_region_without_an_entry_keeps_the_name_of_its_node() -> None:
    ontology = {"actions": {"Scan": "Scanning"}}
    _, graph = _hard(ontology)

    assert graph.vertex("r1").operator is None
    assert graph.vertex("r1_success").operator is None
    text = to_text(graph, labels="operator")
    assert "scan_and_track --[branch 1]--> Scanning" in text
    assert "Scanning --[success]--> scan_and_track: branch succeeded" in text


def test_a_phase_on_a_region_entry_is_reported_and_not_used() -> None:
    ontology = {"actions": {"Parallel": {"label": "Searching", "phase": "Search"}}}
    _, graph = _hard(ontology)

    assert graph.vertex("r1").operator == Operator(label="Searching")
    (diagnostic,) = [d for d in graph.diagnostics if d.code == "ontology-region-phase"]
    assert diagnostic.severity is Severity.WARNING
    assert 'Parallel "scan_and_track"' in diagnostic.message
    assert "'Search'" in diagnostic.message


def test_an_entry_for_a_parallel_that_is_only_a_guard_is_a_mismatch() -> None:
    body = "<Sequence><Parallel><IsBatteryOK/><IsNear/></Parallel><Scan/></Sequence>"
    _, graph = _hard({"actions": {"Parallel": "Checking"}}, body)

    assert not graph.regions
    assert "ontology-kind-mismatch" in _codes(graph)


def test_coverage_counts_actions_only_on_a_graph_with_regions_and_loops() -> None:
    flat, graph = _hard()
    coverage = ontology_coverage(flat, graph)

    # FlyTo, Scan and Track are the actions; the region, its two branch ends
    # and the count of the retry are not counted, labelled or not.
    assert (coverage.actions, coverage.labelled_actions) == (3, 2)
    assert coverage.unlabelled_actions == ("Track",)
    assert (coverage.conditions, coverage.labelled_conditions) == (1, 1)
    assert coverage.unlabelled_conditions == ()

    flat, bare = _hard({"actions": {"Scan": "Scanning"}})
    coverage = ontology_coverage(flat, bare)
    assert (coverage.actions, coverage.labelled_actions) == (3, 1)
    assert "Parallel" not in coverage.unlabelled_actions


def test_labels_leave_the_hash_of_a_graph_with_cycles_and_regions() -> None:
    config = _config(HARD_ONTOLOGY)
    flat = flatten(parse_string(tree_xml(HARD, extra=MODEL), config=config, source="t.xml"))
    plain = simplify_guards(build_graph(flat))

    labelled = apply_ontology(plain, flat, config.ontology)

    assert hashing.graph_hash(labelled) == hashing.graph_hash(plain)
    assert labelled.regions == plain.regions
    assert [(e.source, e.target, e.outcome, e.branch) for e in labelled.edges] == [
        (e.source, e.target, e.outcome, e.branch) for e in plain.edges
    ]


def test_a_preset_that_behaves_like_a_parallel_can_have_a_label() -> None:
    config = config_from_dict(
        {
            "nodes": {"SearchAndTrack": "parallel", "Again": "retry"},
            "ontology": {"actions": {"SearchAndTrack": "Searching and tracking"}},
        }
    )
    body = (
        '<SearchAndTrack success_threshold="2" failure_threshold="1">'
        "<Scan/><Track/></SearchAndTrack>"
    )
    flat = flatten(parse_string(tree_xml(body), config=config, source="t.xml"))
    graph = apply_ontology(build_graph(flat), flat, config.ontology)

    assert graph.vertex("r1").operator == Operator(label="Searching and tracking")
    assert "Searching and tracking --[branch 2]--> Track" in to_text(graph, labels="operator")

    with pytest.raises(ConfigError, match="Again is listed under nodes"):
        config_from_dict(
            {"nodes": {"Again": "retry"}, "ontology": {"actions": {"Again": "Trying again"}}}
        )
    with pytest.raises(ConfigError, match="SearchAndTrack is listed under nodes"):
        config_from_dict(
            {
                "nodes": {"SearchAndTrack": "parallel"},
                "ontology": {"conditions": {"SearchAndTrack": "searching"}},
            }
        )


# ---------------------------------- kind: safety is not a safety action ---

SAFETY_KIND = {
    "actions": {
        "Land": {"label": "Emergency landing", "kind": "safety"},
        "FlyTo": {"label": "Flying", "kind": "motion"},
    }
}


SAFETY_KIND_MESSAGE = (
    "Land: its ontology entry has the kind 'safety', but it is not listed under "
    "safety.actions, so the lint safety rules do not apply to it; add it there if "
    "the robot relies on it to stay safe"
)


def _safety_diagnostics(config: Config) -> list[tuple[str, Severity, str]]:
    flat = flatten(parse_string(tree_xml(MISSION, extra=HOME + MODEL), config=config))
    graph = apply_ontology(build_graph(flat), flat, config.ontology, safety=config.safety)
    return [
        (d.code, d.severity, d.message)
        for d in graph.diagnostics
        if d.code == "ontology-safety-kind"
    ]


def test_an_entry_of_kind_safety_that_is_not_a_safety_action_is_pointed_out() -> None:
    # The trap: `kind` is a free tag for operators, and lint does not read it.
    assert _safety_diagnostics(_config(SAFETY_KIND)) == [
        (
            "ontology-safety-kind",
            Severity.INFO,
            SAFETY_KIND_MESSAGE,
        )
    ]


def test_a_safety_action_of_kind_safety_is_what_is_meant() -> None:
    by_type = _config(SAFETY_KIND, safety={"actions": ["Land"]})
    by_name = _config(SAFETY_KIND, safety={"actions": ["land_now"]})

    assert _safety_diagnostics(by_type) == []
    flat = flatten(
        parse_string(tree_xml('<Sequence><Land name="land_now"/></Sequence>'), config=by_name)
    )
    graph = apply_ontology(build_graph(flat), flat, by_name.ontology, safety=by_name.safety)
    assert "ontology-safety-kind" not in _codes(graph)


def test_the_kind_is_read_whatever_its_case_and_only_for_actions_of_this_tree() -> None:
    shouting = {"actions": {"Land": {"kind": " Safety "}, "Elsewhere": {"kind": "safety"}}}

    (found,) = _safety_diagnostics(_config(shouting))

    assert found[2].startswith("Land: ")


def test_the_safety_kind_is_only_checked_when_the_safety_actions_are_given() -> None:
    # apply_ontology on its own does not know the config's safety section.
    assert "ontology-safety-kind" not in _codes(_labelled(ontology=SAFETY_KIND))


def test_analyze_points_out_a_safety_kind_without_a_safety_action(tmp_path: Path) -> None:
    tree, config = _write(tmp_path, SAFETY_KIND)

    result = beehave.analyze(tree, config=load_config(config))

    assert "ontology-safety-kind" in _codes(result.graph)


def test_the_example_config_tags_its_failsafe_as_a_safety_action() -> None:
    config = load_config(EXAMPLES / "beehave.yaml")

    result = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml", config=config)

    assert config.safety == {"LandNow"}
    assert "ontology-safety-kind" not in _codes(result.graph)
    report = beehave.find_gaps(result.graph, result.tree, config=config)
    first = report.findings[0]
    assert (first.rule.name, first.severity) == ("safety-fall-through", Severity.ERROR)
