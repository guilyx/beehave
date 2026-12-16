"""The ontology: operator labels, phases and tags from ``beehave.yaml``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

import beehave
from beehave.cli import main
from beehave.config import Config, config_from_dict, load_config
from beehave.diagnostics import Severity
from beehave.errors import ConfigError
from beehave.flatten import flatten
from beehave.graph import Operator
from beehave.ontology import (
    Ontology,
    OntologyEntry,
    apply_ontology,
    ontology_coverage,
    render_template,
)
from beehave.parsers import parse_string
from beehave.render import to_dot, to_json, to_mermaid, to_text
from beehave.walk import build_graph
from tests.conftest import EXAMPLES, tree_xml

if TYPE_CHECKING:
    from pathlib import Path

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
