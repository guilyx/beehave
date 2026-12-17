"""Renderers: text, Mermaid, Graphviz DOT and JSON."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from xml.sax.saxutils import quoteattr

import pytest
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

from beehave.config import config_from_dict
from beehave.flatten import flatten
from beehave.live import next_actions
from beehave.ontology import apply_ontology
from beehave.parsers import parse_file, parse_string
from beehave.render import to_dot, to_json, to_mermaid, to_text
from beehave.simplify import simplify_guards
from beehave.walk import build_graph
from tests.conftest import EXAMPLES, tree_xml

if TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion

    from beehave.graph import ActionGraph


class _TextSnapshot(SingleFileSnapshotExtension):
    _write_mode = WriteMode.TEXT
    file_extension = "txt"


class _MermaidSnapshot(_TextSnapshot):
    file_extension = "mmd"


class _DotSnapshot(_TextSnapshot):
    file_extension = "dot"


class _JsonSnapshot(_TextSnapshot):
    file_extension = "json"


_COND_CD = '<TreeNodesModel><Condition ID="C"/><Condition ID="D"/></TreeNodesModel>'


def _graph(body: str, extra: str = "") -> ActionGraph:
    return build_graph(flatten(parse_string(tree_xml(body, extra=extra), source="t.xml")))


@pytest.fixture
def drone(monkeypatch: pytest.MonkeyPatch) -> ActionGraph:
    # Relative path, so locations in snapshots do not depend on the checkout.
    monkeypatch.chdir(EXAMPLES / "aerial")
    return build_graph(flatten(parse_file("drone_mission.xml")))


# ------------------------------------------------------------------ text ---


def test_text_reads_like_the_design_doc() -> None:
    g = _graph(
        "<Sequence><A/><Fallback><Sequence><C/><B/></Sequence><X/></Fallback></Sequence>",
        extra='<TreeNodesModel><Condition ID="C"/></TreeNodesModel>',
    )

    assert to_text(g) == (
        "START --> A\n"
        "A --[success and C]--> B\n"
        "A --[success and not C]--> X\n"
        "A --[failure]--> FAILURE\n"
        "B --[success]--> SUCCESS\n"
        "B --[failure]--> X\n"
        "X --[success]--> SUCCESS\n"
        "X --[failure]--> FAILURE\n"
    )


_ALTERNATIVES = (
    "<Sequence><A/><Fallback><C/><Sequence><D/><E/></Sequence></Fallback><B/></Sequence>"
)
_CONDITIONS = (
    '<TreeNodesModel><Condition ID="C"/><Condition ID="D"/><Condition ID="E"/></TreeNodesModel>'
)


def _merged() -> ActionGraph:
    return simplify_guards(_graph(_ALTERNATIVES, extra=_CONDITIONS))


def test_text_writes_a_guard_with_alternatives_in_parentheses() -> None:
    assert to_text(_merged()).splitlines()[:3] == [
        "START --> A",
        "A --[success and (C or (D and E))]--> B",
        "A --[success and ((not C and not D) or (not C and not E))]--> FAILURE",
    ]


def test_text_writes_alternatives_from_start_without_parentheses() -> None:
    g = simplify_guards(_graph("<Sequence><Fallback><C/><D/></Fallback><A/></Sequence>", _COND_CD))

    assert to_text(g).splitlines()[:2] == [
        "START --[C or D]--> A",
        "START --[not C and not D]--> FAILURE",
    ]


def test_mermaid_and_dot_carry_the_same_label() -> None:
    g = _merged()

    assert '    a1 -->|"success and (C or (D and E))"| a2' in to_mermaid(g).splitlines()
    assert '  "a1" -> "a2" [label="success and (C or (D and E))"' in to_dot(g)


def test_json_writes_a_guard_as_alternatives_of_terms() -> None:
    data: dict[str, Any] = json.loads(to_json(_merged()))

    assert data["guards"] == "simplified"
    assert [
        [(term["condition"], term["holds"], term["epoch"]) for term in alternative]
        for alternative in data["edges"][1]["guard"]
    ] == [[("C", True, 0)], [("D", True, 0), ("E", True, 0)]]
    assert data["edges"][0]["guard"] == []


def test_text_disambiguates_actions_with_the_same_label() -> None:
    text = to_text(_graph("<Sequence><Fly/><Fly/></Sequence>"))

    assert "START --> Fly#1\n" in text
    assert "Fly#1 --[success]--> Fly#2\n" in text


def test_text_lists_notes_after_the_edges() -> None:
    text = to_text(_graph('<RetryUntilSuccessful num_attempts="3"><A/></RetryUntilSuccessful>'))

    assert text.endswith("\nnotes:\n  A: retry ×3\n")


def test_text_snapshot(drone: ActionGraph, snapshot: SnapshotAssertion) -> None:
    assert to_text(drone) == snapshot(extension_class=_TextSnapshot)


# --------------------------------------------------------------- mermaid ---


def test_mermaid_is_a_top_down_flowchart() -> None:
    lines = to_mermaid(_graph("<A/>")).splitlines()

    assert "flowchart TD" in lines
    assert '    a1["A"]' in lines
    assert "    start --> a1" in lines
    assert '    a1 -->|"success"| success' in lines


def test_mermaid_draws_failure_edges_dashed() -> None:
    assert '    a1 -.->|"failure"| failure' in to_mermaid(_graph("<A/>")).splitlines()


def test_mermaid_escapes_labels() -> None:
    out = to_mermaid(_graph('<Action ID="A" name="say &quot;hi&quot; &lt;now&gt; #1"/>'))

    assert 'a1["say #quot;hi#quot; #lt;now#gt; #35;1"]' in out


def test_mermaid_snapshot(drone: ActionGraph, snapshot: SnapshotAssertion) -> None:
    assert to_mermaid(drone) == snapshot(extension_class=_MermaidSnapshot)


# ------------------------------------------------------------------- dot ---


def test_dot_is_a_digraph_named_after_the_tree() -> None:
    out = to_dot(_graph("<A/>"))

    assert 'digraph "Main" {' in out.splitlines()
    assert '  "start" -> "a1" [color="#1b1813"];' in out
    assert '  "a1" -> "failure" [label="failure"' in out


def test_dot_escapes_labels() -> None:
    out = to_dot(_graph('<Action ID="A" name="a &quot;b&quot; c\\d"/>'))

    assert '"a1" [label="a \\"b\\" c\\\\d"' in out


def test_dot_snapshot(drone: ActionGraph, snapshot: SnapshotAssertion) -> None:
    assert to_dot(drone) == snapshot(extension_class=_DotSnapshot)


# ------------------------------------------------------------------ json ---


def test_json_document_shape() -> None:
    data: dict[str, Any] = json.loads(
        to_json(_graph('<Sequence><C/><Fly zone="3"/></Sequence>', extra=_COND))
    )

    assert data["schema"] == "beehave.action-graph"
    assert data["version"] == 3
    assert data["guards"] == "raw"
    assert data["tree"] == "Main"
    assert data["source_format"] == "btcpp-v3"
    assert data["nodes"][1] == {
        "id": "a1",
        "kind": "action",
        "label": "Fly",
        "region": None,
        "type": "Fly",
        "ports": {"zone": "3"},
        "notes": [],
        "subtrees": [],
        "location": {"file": "t.xml", "line": 1},
        "tree_node": {"path": "Sequence/Fly", "uid": 3, "index": 2, "runtime_path": "Fly::3"},
        "operator": None,
    }
    assert data["edges"][0] == {
        "from": "start",
        "to": "a1",
        "outcome": None,
        "branch": None,
        "guard": [
            [
                {
                    "condition": "C",
                    "key": "C()",
                    "epoch": 0,
                    "holds": True,
                    "text": "C",
                    "tree_node": {
                        "path": "Sequence/C",
                        "uid": 2,
                        "index": 1,
                        "runtime_path": "C::2",
                    },
                    "operator_label": None,
                }
            ]
        ],
    }


def test_json_includes_diagnostics() -> None:
    data = json.loads(to_json(_graph("<Parallel><A/><B/></Parallel>")))

    assert data["diagnostics"][0]["code"] == "approximated"
    assert data["diagnostics"][0]["node_type"] == "Parallel"
    assert data["diagnostics"][0]["severity"] == "warning"


def test_json_snapshot(drone: ActionGraph, snapshot: SnapshotAssertion) -> None:
    assert to_json(drone) == snapshot(extension_class=_JsonSnapshot)


_COND = '<TreeNodesModel><Condition ID="C"/></TreeNodesModel>'


# ----------------------------------------------------------------- theme ---


def test_mermaid_colours_edges_by_outcome() -> None:
    lines = to_mermaid(_graph("<Sequence><A/><B/></Sequence>")).splitlines()

    assert "    linkStyle 0 stroke:#1b1813,stroke-width:1.75px" in lines
    assert "    linkStyle 1,3 stroke:#107550,stroke-width:1.75px" in lines
    assert "    linkStyle 2,4 stroke:#b93917,stroke-width:1.75px,stroke-dasharray:7 4" in lines


def test_dot_colours_edges_by_outcome_and_keeps_dashes_for_failure() -> None:
    out = to_dot(_graph("<A/>"))

    assert '"a1" -> "success" [label="success", color="#107550"' in out
    assert '"a1" -> "failure" [label="failure", color="#b93917", style=dashed' in out


def test_mermaid_output_carries_its_theme() -> None:
    out = to_mermaid(_graph("<A/>"))

    assert out.startswith("---\nconfig:\n")
    assert '    edgeLabelBackground: "#f5f0e9"' in out.splitlines()


# ------------------------------------------- loops, halted edges, regions ---

_REGION = (
    '<ReactiveSequence><C/><Parallel success_threshold="2"><A/><B/></Parallel></ReactiveSequence>'
)


def test_text_names_branches_and_lists_what_ends_a_region() -> None:
    assert to_text(_graph(_REGION, _COND)) == (
        "START --[C]--> Parallel\n"
        "START --[not C]--> FAILURE\n"
        "Parallel --[branch 1]--> A\n"
        "Parallel --[branch 2]--> B\n"
        "Parallel --[success]--> SUCCESS\n"
        "Parallel --[failure]--> FAILURE\n"
        "Parallel --[halted and not C]--> FAILURE\n"
        "A --[success]--> Parallel: branch succeeded\n"
        "A --[failure]--> Parallel: branch failed\n"
        "B --[success]--> Parallel: branch succeeded\n"
        "B --[failure]--> Parallel: branch failed\n"
        "\n"
        "notes:\n"
        "  Parallel: succeeds when all 2 branches succeed\n"
        "  Parallel: fails when 1 branch fails\n"
    )


def test_text_tells_regions_with_one_label_apart() -> None:
    text = to_text(
        _graph(
            '<Sequence><Parallel success_threshold="1"><A/><B/></Parallel>'
            '<Parallel success_threshold="1"><A/><B/></Parallel></Sequence>'
        )
    )

    assert "Parallel#1 --[success]--> Parallel#2\n" in text
    assert "A#2 --[success]--> Parallel#2: branch succeeded\n" in text


def test_text_shows_a_loop_as_an_edge_back() -> None:
    text = to_text(_graph('<RetryUntilSuccessful num_attempts="3"><A/></RetryUntilSuccessful>'))

    assert "A --[failure and fewer than 3 attempts failed]--> A\n" in text
    assert "A --[failure and 3 attempts failed]--> FAILURE\n" in text


def test_mermaid_draws_a_region_as_a_subgraph_and_halted_edges_thick() -> None:
    lines = to_mermaid(_graph(_REGION, _COND)).splitlines()

    start = lines.index('    subgraph r1_region["Parallel"]')
    assert lines[start + 1].startswith('        r1{{"Parallel<br/><small>succeeds when all 2')
    assert lines[start + 2 : start + 7] == [
        '        a1["A"]',
        '        a2["B"]',
        '        r1_success(["branch succeeded"])',
        '        r1_failure(["branch failed"])',
        "    end",
    ]
    assert '    r1 -->|"branch 1"| a1' in lines
    assert '    r1 ==>|"halted and not C"| failure' in lines
    assert "    linkStyle 6 stroke:#063e7d,stroke-width:3px" in lines
    assert "    class r1 parallel" in lines
    assert any(line.startswith("    style r1_region fill:#fdfbf9") for line in lines)


def test_mermaid_nests_regions_and_closes_them_in_order() -> None:
    lines = to_mermaid(
        _graph(
            '<Sequence><Parallel success_threshold="2"><A/>'
            '<Parallel success_threshold="1"><B/><X/></Parallel></Parallel><Y/></Sequence>'
        )
    ).splitlines()

    start = lines.index('    subgraph r1_region["Parallel"]')
    assert [line.strip().split("[")[0].split("(")[0].split("{")[0] for line in lines[start:]][
        :14
    ] == [
        "subgraph r1_region",
        "r1",
        "a1",
        "subgraph r2_region",
        "r2",
        "a2",
        "a3",
        "r2_success",
        "r2_failure",
        "end",
        "r1_success",
        "r1_failure",
        "end",
        "a4",
    ]
    assert lines[start + 3].startswith("        subgraph")
    assert lines[start + 9] == "        end"


def test_mermaid_only_styles_regions_that_exist() -> None:
    out = to_mermaid(_graph("<A/>"))

    assert "parallel" not in out
    assert "branch_" not in out


def test_dot_draws_a_region_as_a_cluster_and_halted_edges_bold() -> None:
    lines = to_dot(_graph(_REGION, _COND)).splitlines()

    start = lines.index('  subgraph "cluster_r1" {')
    assert lines[start + 1] == (
        '    label="Parallel"; style="rounded,dashed"; color="#4b4740"; fontcolor="#4b4740";'
    )
    assert lines[start + 2].startswith('    "r1" [label="Parallel\\nsucceeds when all 2')
    assert lines[start + 7] == "  }"
    assert '  "r1" -> "a1" [label="branch 1", color="#1b1813"];' in lines
    assert '  "r1" -> "failure" [label="halted and not C", color="#063e7d", style=bold];' in lines


def test_json_carries_regions_branches_and_halted_edges() -> None:
    data = json.loads(to_json(_graph(_REGION, _COND)))

    assert data["version"] == 3
    assert data["regions"] == [
        {
            "id": "r1",
            "kind": "parallel",
            "branches": 2,
            "success": 2,
            "failure": 1,
            "waits_for_all": False,
            "nodes": ["a1", "a2", "r1_success", "r1_failure"],
        }
    ]
    nodes = {node["id"]: node for node in data["nodes"]}
    assert (nodes["r1"]["kind"], nodes["r1"]["region"]) == ("parallel", None)
    assert nodes["r1"]["tree_node"]["path"] == "ReactiveSequence/Parallel"
    assert nodes["a1"]["region"] == "r1"
    assert nodes["r1_failure"] == {
        "id": "r1_failure",
        "kind": "branch_failure",
        "label": "branch failed",
        "region": "r1",
    }
    edges = [(e["from"], e["outcome"], e["branch"], e["to"]) for e in data["edges"]]
    assert ("r1", None, 0, "a1") in edges
    assert ("r1", "halted", None, "failure") in edges
    assert ("start", None, None, "r1") in edges


def test_json_of_a_graph_without_regions_has_an_empty_list() -> None:
    data = json.loads(to_json(_graph("<A/>")))

    assert data["regions"] == []
    assert {node["region"] for node in data["nodes"]} == {None}
    assert {edge["branch"] for edge in data["edges"]} == {None}


# ------------------------------------------- nested loops of one kind ---


def test_every_renderer_says_which_of_two_nested_loops_a_count_belongs_to() -> None:
    walked = _graph(
        '<Fallback><RetryUntilSuccessful name="mission" num_attempts="3">'
        '<RetryUntilSuccessful name="leg" num_attempts="3"><A/></RetryUntilSuccessful>'
        "</RetryUntilSuccessful><B/></Fallback>"
    )
    merged = simplify_guards(walked)
    both = "leg: 3 attempts failed and mission: fewer than 3 attempts failed"

    assert f"A --[failure and {both}]--> A" in to_text(walked)
    assert both in to_mermaid(walked)
    assert both in to_dot(walked)
    # The HTML viewer writes its arcs and sentences from these texts: the page
    # embeds this document unchanged.
    terms = [
        [term["text"] for term in alternative]
        for edge in json.loads(to_json(walked))["edges"]
        for alternative in edge["guard"]
    ]
    assert both.split(" and ") in terms
    assert both in [hint.guard for hint in next_actions(walked, "a1")]
    # Merged, the two ways back are one edge, and no term is said twice or contradicts another.
    assert (
        "A --[failure and (leg: fewer than 3 attempts failed or "
        "mission: fewer than 3 attempts failed)]--> A"
    ) in to_text(merged)
    assert "A --[failure and leg: 3 attempts failed and mission: 3 attempts failed]--> B" in (
        to_text(merged)
    )


# ------------------------------------------------ hostile names (comments) ---

DOT_BREAKOUT = (
    'M\ndigraph pwn { a [label="click me", URL="javascript:alert(document.domain)", '
    'image="/etc/hostname"] }\n//'
)
MERMAID_BREAKOUT = 'M\n%%{init: {"themeCSS": ".node rect { fill: red }", "fontFamily": "x"}}%%\n%% '


def _xml_named(tree_id: str) -> str:
    body = "<Sequence><A/><B/></Sequence>"
    return f"<root><BehaviorTree ID={quoteattr(tree_id)}>{body}</BehaviorTree></root>"


def _named(tree_id: str) -> ActionGraph:
    return build_graph(flatten(parse_string(_xml_named(tree_id))))


@pytest.mark.parametrize("tree_id", [DOT_BREAKOUT, "M\rdigraph x {}", "M\u2028digraph x {}"])
def test_a_tree_id_cannot_end_the_comment_of_a_dot_file(tree_id: str) -> None:
    graph = _named(tree_id)
    assert graph.tree == tree_id

    lines = to_dot(graph).split("\n")

    assert lines[0].startswith("// Beehave action graph: M\\")
    assert lines[1].startswith('digraph "M')
    # One graph, and every line after the comment is Beehave's own.
    assert sum(line.lstrip().startswith(("digraph", "//")) for line in lines) == 2
    assert all(line.startswith(("  ", "}")) for line in lines[2:-1])


def test_a_tree_id_cannot_add_a_mermaid_directive() -> None:
    graph = _named(MERMAID_BREAKOUT)

    lines = to_mermaid(graph).split("\n")

    comment = next(i for i, line in enumerate(lines) if line.startswith("%% Beehave"))
    assert lines[comment + 1] == "flowchart TD"
    assert "\\n" in lines[comment]
    assert "%%{" not in lines[comment]
    assert "}%%" not in lines[comment]
    assert not any("init" in line for line in lines[comment + 1 :])


def test_a_phase_view_comment_is_as_safe_as_the_action_graph_one() -> None:
    config = config_from_dict({"ontology": {"actions": {"A": {"phase": "Go"}}}})
    flat = flatten(parse_string(_xml_named(DOT_BREAKOUT), config=config))
    graph = apply_ontology(build_graph(flat), flat, config.ontology)

    dot = to_dot(graph, view="phases").split("\n")
    mermaid = to_mermaid(graph, view="phases").split("\n")

    assert dot[0].startswith("// Beehave phase view: M\\ndigraph pwn")
    assert dot[1].startswith('digraph "M')
    assert sum(line.startswith("%%") for line in mermaid) == 1


def test_the_comment_of_an_ordinary_tree_is_unchanged() -> None:
    graph = _named("Mission 100% (v2)")

    assert to_dot(graph).split("\n")[0] == "// Beehave action graph: Mission 100% (v2) (btcpp-v3)"
    assert "%% Beehave action graph: Mission 100% (v2) (btcpp-v3)" in to_mermaid(graph)
