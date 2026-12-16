"""The published JSON Schema of the graph document.

Every example and every public tree is rendered to JSON, with simplified
guards and with raw ones, and checked against the schema, in a strict form
that refuses undocumented fields. The check
itself is `tests/schema_check.py`; where the `jsonschema` package is
installed it is run as well.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

import beehave
from beehave.cli import main
from beehave.config import load_config
from beehave.render.json import SCHEMA, VERSION, to_dict
from beehave.schema import SCHEMAS, schema_text
from tests import schema_check
from tests.conftest import EXAMPLES, FIXTURES, ROOT, tree_xml
from tests.integration.test_public_trees import NAV2_MODELS, V3_TREES, V4_TREES

if TYPE_CHECKING:
    from pathlib import Path

PUBLIC = FIXTURES / "public"
EXAMPLE_TREES = sorted(EXAMPLES.glob("*/*.xml"))
EXAMPLE_PY_TREES = sorted(EXAMPLES.glob("*/*.py"))
SCHEMA_DATA = beehave.json_schema()
STRICT = schema_check.strict(SCHEMA_DATA)


GUARDS = pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])


def _document(
    *files: Path, tree: str | None = None, config: bool = False, simplify: bool = True
) -> dict[str, Any]:
    settings = load_config(EXAMPLES / "beehave.yaml") if config else None
    graph = beehave.analyze(*files, tree=tree, config=settings, simplify=simplify).graph
    return to_dict(graph)


def _public_documents() -> list[Any]:
    cases = []
    for name, relative in V3_TREES:
        files = [PUBLIC / relative]
        if relative.startswith("nav2/"):
            files.append(NAV2_MODELS)
        cases.append(pytest.param(tuple(files), None, id=f"v3-{name}"))
    for name, relatives, tree in V4_TREES:
        cases.append(pytest.param(tuple(PUBLIC / r for r in relatives), tree, id=f"v4-{name}"))
    return cases


def _assert_valid(document: dict[str, Any]) -> None:
    assert schema_check.errors(document, STRICT) == []
    # A round trip through text: what a reader of the file sees.
    assert schema_check.errors(json.loads(json.dumps(document)), STRICT) == []


# ------------------------------------------------------------ the schema ---


def test_schema_is_shipped_with_the_package_and_names_the_document() -> None:
    assert VERSION == 2
    assert SCHEMAS["action-graph"] == f"action-graph-{VERSION}.json"
    assert SCHEMA_DATA["title"] == "Beehave action graph, version 2"
    assert SCHEMA_DATA["$schema"] == "http://json-schema.org/draft-07/schema#"
    assert SCHEMA_DATA["$id"].endswith(f"/schema/action-graph-{VERSION}.json")
    assert SCHEMA_DATA["properties"]["schema"]["const"] == SCHEMA
    assert SCHEMA_DATA["properties"]["version"]["const"] == VERSION


def test_schema_text_is_the_shipped_file_and_parses_to_the_same_data() -> None:
    assert json.loads(schema_text()) == SCHEMA_DATA
    assert beehave.json_schema("action-graph") == SCHEMA_DATA


def test_unknown_schema_name_is_an_error() -> None:
    with pytest.raises(beehave.BeehaveError, match="no schema named 'nope'; there is: action-g"):
        beehave.json_schema("nope")


def test_docs_site_serves_the_same_schema_at_its_id() -> None:
    served = ROOT / "docs" / "schema" / SCHEMAS["action-graph"]

    assert served.read_text(encoding="utf-8") == schema_text(), (
        f"copy src/beehave/schemas/{served.name} to docs/schema/"
    )
    assert SCHEMA_DATA["$id"] == f"https://guilyx.github.io/beehave/schema/{served.name}"


def test_only_the_schema_of_the_version_that_is_written_is_shipped() -> None:
    # Version 1 documents never had a published schema, so there is no file for it.
    shipped = sorted(p.name for p in (ROOT / "src" / "beehave" / "schemas").glob("*.json"))
    served = sorted(p.name for p in (ROOT / "docs" / "schema").glob("*.json"))

    assert shipped == served == sorted(SCHEMAS.values()) == ["action-graph-2.json"]


def test_published_schema_lets_unknown_fields_through() -> None:
    # The compatibility promise: a newer Beehave may add fields within one version.
    document = _document(EXAMPLE_TREES[0])
    document["added_later"] = True
    document["nodes"][1]["added_later"] = {"any": "thing"}
    document["edges"][0]["added_later"] = 1

    assert schema_check.errors(document, SCHEMA_DATA) == []
    assert len(schema_check.errors(document, STRICT)) == 3


def test_published_schema_lets_unknown_fields_through_inside_a_guard() -> None:
    document = _document(EXAMPLES / "aerial" / "drone_mission.xml", config=True)
    document["edges"][0]["guard"][0][0]["added_later"] = "x"
    document["phase_view"]["edges"][0]["added_later"] = "x"

    assert schema_check.errors(document, SCHEMA_DATA) == []
    assert len(schema_check.errors(document, STRICT)) == 2


def test_everything_the_renderer_writes_is_required() -> None:
    # Version 2 is published with all of it, so a reader may rely on each field.
    document = _document(EXAMPLES / "aerial" / "drone_mission.xml", config=True)

    assert set(SCHEMA_DATA["required"]) == set(document)
    definitions = SCHEMA_DATA["definitions"]
    assert set(definitions["guard_term"]["required"]) == set(document["edges"][0]["guard"][0][0])
    assert set(definitions["edge"]["required"]) == set(document["edges"][0])
    assert set(definitions["phase_edge"]["required"]) == set(document["phase_view"]["edges"][0])
    assert set(definitions["phase_view"]["required"]) == set(document["phase_view"])


def test_a_version_1_document_is_refused() -> None:
    # Version 1 had one flat list of terms per guard, and no `guards` or `epoch`.
    document = _document(EXAMPLES / "aerial" / "drone_mission.xml", config=True)
    document["version"] = 1
    del document["guards"]
    for edge in document["edges"] + document["phase_view"]["edges"]:
        edge["guard"] = [
            {name: value for name, value in term.items() if name != "epoch"}
            for alternative in edge["guard"]
            for term in alternative
        ]

    found = schema_check.errors(document, SCHEMA_DATA)

    assert "$.version: 1 is not 2" in found
    assert "$: 'guards' is missing" in found
    assert any(line.startswith("$.edges[0].guard[0]:") and "array" in line for line in found)


def test_every_object_of_the_schema_is_described() -> None:
    def walk(node: Any, at: str) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert "properties" in node or "additionalProperties" in node, at
            for name, value in node.items():
                walk(value, f"{at}/{name}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{at}/{index}")

    walk(SCHEMA_DATA, "#")


# ------------------------------------------------------------- documents ---


@pytest.mark.parametrize("path", EXAMPLE_TREES, ids=lambda p: p.stem)
@pytest.mark.parametrize("config", [False, True], ids=["plain", "ontology"])
@GUARDS
def test_examples_match_the_schema(path: Path, config: bool, simplify: bool) -> None:
    document = _document(path, config=config, simplify=simplify)

    _assert_valid(document)
    assert document["guards"] == ("simplified" if simplify else "raw")
    assert (document["phase_view"] is not None) == config


@pytest.mark.parametrize("path", EXAMPLE_PY_TREES, ids=lambda p: f"{p.stem}-py")
@GUARDS
def test_py_trees_examples_match_the_schema(path: Path, simplify: bool) -> None:
    pytest.importorskip("py_trees")
    config = load_config(EXAMPLES / "beehave.yaml")
    root = beehave.load_py_trees(f"{path}:create_root")

    _assert_valid(to_dict(beehave.analyze_py_trees(root, config=config, simplify=simplify).graph))


@pytest.mark.parametrize(("files", "tree"), _public_documents())
@GUARDS
def test_public_trees_match_the_schema(
    files: tuple[Path, ...], tree: str | None, simplify: bool
) -> None:
    _assert_valid(_document(*files, tree=tree, simplify=simplify))


@pytest.mark.parametrize(("files", "tree"), _public_documents())
@GUARDS
def test_public_trees_with_a_phase_view_match_the_schema(
    files: tuple[Path, ...], tree: str | None, simplify: bool
) -> None:
    # The public trees have no ontology; give every action a phase by its type,
    # so the phase view of each of them is checked as well.
    graph = beehave.analyze(*files, tree=tree, simplify=simplify).graph
    types = sorted({v.type or "" for v in graph.actions})
    phased = replace(
        graph,
        vertices=tuple(
            replace(v, operator=beehave.Operator(phase=f"P{types.index(v.type) % 3}"))
            if v.type is not None
            else v
            for v in graph.vertices
        ),
    )

    document = to_dict(phased)

    _assert_valid(document)
    assert (document["phase_view"] is None) == (not graph.actions)


def test_a_guard_with_alternatives_matches_the_schema() -> None:
    files = (PUBLIC / "v4/auto-apms/auto_apms_mission/config/orchestrator_base.xml",)
    simplified, raw = _document(*files), _document(*files, simplify=False)

    assert (len(simplified["edges"]), len(raw["edges"])) == (34, 101)
    assert max(len(edge["guard"]) for edge in simplified["edges"]) == 2
    assert max(len(edge["guard"]) for edge in raw["edges"]) == 1
    _assert_valid(simplified)
    _assert_valid(raw)


@GUARDS
def test_a_tree_read_from_a_string_matches_the_schema(simplify: bool) -> None:
    # No file name, so locations have `file: null`.
    document = beehave.parse_string(tree_xml("<Sequence><A/><B/></Sequence>"))
    graph = beehave.build_graph(beehave.flatten(document))

    _assert_valid(to_dict(beehave.simplify_guards(graph) if simplify else graph))


# ------------------------------------------------- the schema says no too ---


def _break(document: dict[str, Any], path: list[str | int], value: Any) -> dict[str, Any]:
    broken = copy.deepcopy(document)
    target: Any = broken
    for key in path[:-1]:
        target = target[key]
    if value is ...:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return broken


BROKEN: list[tuple[list[str | int], Any, str]] = [
    (["schema"], "something.else", "is not 'beehave.action-graph'"),
    (["version"], 1, "is not 2"),
    (["version"], True, "is not 2"),
    (["guards"], ..., "'guards' is missing"),
    (["guards"], "minimal", "is not one of"),
    (["graph_hash"], "md5:abc", "does not match"),
    (["tree_hash"], 7, "matches 0 of the 2 alternatives"),
    (["nodes"], ..., "'nodes' is missing"),
    (["nodes", 0, "kind"], "phase", "is not one of"),
    (["nodes", 1, "type"], ..., "'type' is missing"),
    (["nodes", 1, "ports"], {"altitude": 3}, "is not of type string"),
    (["nodes", 1, "notes"], "retry", "is not of type array"),
    (["nodes", 1, "tree_node", "uid"], 0, "matches 0 of the 2 alternatives"),
    (["nodes", 1, "operator"], {"label": "x"}, "matches 0 of the 2 alternatives"),
    (["edges", 0, "outcome"], "skipped", "is not one of"),
    (["edges", 0, "to"], ..., "'to' is missing"),
    (["edges", 0, "guard", 0, 0, "holds"], "yes", "is not of type boolean"),
    (["edges", 0, "guard", 0, 0, "epoch"], ..., "'epoch' is missing"),
    (["edges", 0, "guard", 0, 0, "epoch"], -1, "is less than 0"),
    (["edges", 0, "guard", 0, 0, "text"], ..., "'text' is missing"),
    (["edges", 0, "guard", 0, 0, "operator_label"], ..., "'operator_label' is missing"),
    (["edges", 0, "guard", 0], [], "fewer than 1"),
    (["edges", 0, "guard", 0], {"condition": "C"}, "is not of type array"),
    (["edges", 0, "guard"], None, "is not of type array"),
    (["diagnostics", 0, "severity"], "fatal", "is not one of"),
    (["diagnostics", 0, "location", "line"], "12", "matches 0 of the 2 alternatives"),
    (["phase_view"], ..., "'phase_view' is missing"),
    (["phase_view"], [], "matches 0 of the 2 alternatives"),
    (["phase_view", "edges", 0, "guard", 0], [], "matches 0 of the 2 alternatives"),
    (["phase_view", "edges", 0, "guard", 0, 0, "epoch"], ..., "matches 0 of the 2 alternatives"),
    (["phase_view", "unphased"], ..., "matches 0 of the 2 alternatives"),
    (["phase_view", "nodes", 1, "actions"], ..., "matches 0 of the 2 alternatives"),
    (["phase_view", "nodes", 1, "visit"], 0, "matches 0 of the 2 alternatives"),
    (["phase_view", "nodes", 1, "kind"], "group", "matches 0 of the 2 alternatives"),
    (["phase_view", "edges", 0, "exact"], ..., "matches 0 of the 2 alternatives"),
    (["phase_view", "edges", 0, "transitions"], [-1], "matches 0 of the 2 alternatives"),
]


@pytest.mark.parametrize(("path", "value", "message"), BROKEN, ids=[str(b[0]) for b in BROKEN])
def test_schema_refuses_a_broken_document(path: list[str | int], value: Any, message: str) -> None:
    broken = _break(_document(EXAMPLES / "aerial" / "drone_mission.xml", config=True), path, value)

    found = schema_check.errors(broken, SCHEMA_DATA)

    assert found, "the published schema accepted a broken document"
    assert any(message in line for line in found), found


def test_the_checker_refuses_keywords_it_does_not_know() -> None:
    with pytest.raises(NotImplementedError, match="does not know the keyword 'maxLength'"):
        schema_check.errors("x", {"maxLength": 1})


# ------------------------------------------- the same, with `jsonschema` ---


def test_schema_is_a_valid_draft_07_schema() -> None:
    jsonschema = pytest.importorskip("jsonschema")

    jsonschema.Draft7Validator.check_schema(SCHEMA_DATA)
    jsonschema.Draft7Validator.check_schema(STRICT)


@pytest.mark.parametrize("path", EXAMPLE_TREES, ids=lambda p: p.stem)
def test_jsonschema_agrees_on_the_examples(path: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema")

    validator = jsonschema.Draft7Validator(STRICT)

    assert [e.message for e in validator.iter_errors(_document(path, config=True))] == []


@pytest.mark.parametrize(("path", "value", "message"), BROKEN, ids=[str(b[0]) for b in BROKEN])
def test_jsonschema_agrees_on_broken_documents(
    path: list[str | int], value: Any, message: str
) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    broken = _break(_document(EXAMPLES / "aerial" / "drone_mission.xml", config=True), path, value)

    assert list(jsonschema.Draft7Validator(SCHEMA_DATA).iter_errors(broken))


# ------------------------------------------------------------------- CLI ---


def test_schema_command_prints_the_schema(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schema"]) == 0

    assert capsys.readouterr().out == schema_text()


def test_schema_command_writes_to_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "schema.json"

    assert main(["schema", "action-graph", "-o", str(out)]) == 0

    assert json.loads(out.read_text(encoding="utf-8")) == SCHEMA_DATA
    assert capsys.readouterr().out == ""


def test_schema_command_refuses_an_unknown_name() -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["schema", "nope"])

    assert exit_info.value.code == 2
