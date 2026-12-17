"""The published JSON Schema of the graph document.

Every example and every public tree is rendered to JSON, with simplified
guards and with raw ones, and checked against the schema, in a strict form
that refuses undocumented fields. The check
itself is `tests/schema_check.py`; where the `jsonschema` package is
installed it is run as well.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

import beehave
from beehave.cli import main
from beehave.config import config_from_dict, load_config
from beehave.render.json import SCHEMA, VERSION, to_dict
from beehave.schema import SCHEMA_VERSIONS, SCHEMAS, schema_text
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
    assert VERSION == 3
    assert SCHEMAS["action-graph"] == f"action-graph-{VERSION}.json"
    assert SCHEMA_DATA["title"] == "Beehave action graph, version 3"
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


def test_every_published_schema_is_shipped_and_served() -> None:
    # Version 1 documents never had a published schema, so there is no file for it.
    # Version 2 was written by Beehave 0.5 to 0.10: its schema stays published.
    shipped = sorted(p.name for p in (ROOT / "src" / "beehave" / "schemas").glob("*.json"))
    served = sorted(p.name for p in (ROOT / "docs" / "schema").glob("*.json"))

    assert shipped == served == ["action-graph-2.json", "action-graph-3.json"]
    assert sorted(SCHEMA_VERSIONS["action-graph"].values()) == shipped
    assert SCHEMA_VERSIONS["action-graph"][VERSION] == SCHEMAS["action-graph"]
    for name in shipped:
        assert (ROOT / "docs" / "schema" / name).read_bytes() == (
            ROOT / "src" / "beehave" / "schemas" / name
        ).read_bytes()


# ------------------------------------------- version 2 stays what it was ---

RELEASED_V2 = FIXTURES / "schema" / "action-graph-2-drone-0.9.0.json"
"""`graph -f json --raw-guards` of the drone example, as Beehave 0.9.0 wrote it."""
V2_RELEASES = ("0.5.0", "0.6.0", "0.7.0", "0.8.0", "0.9.0", "0.10.0")
"""Every release that wrote version 2. One document of each is kept: the drone
example, written by that release installed from PyPI (0.9.0 with raw guards
and no config, the others with the ``examples/beehave.yaml`` of their tag)."""
ADDED_IN_V2 = {
    "0.7.0": ("operator", "operator_label"),
    "0.8.0": ("phase_view", "text"),
}
"""The fields version 2 gained without a new version, by the release that added them."""


def _released(release: str) -> dict[str, Any]:
    path = FIXTURES / "schema" / f"action-graph-2-drone-{release}.json"
    document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return document


def test_the_version_2_schema_is_pinned() -> None:
    # Any change to a published schema is a visible change: it must be meant,
    # and said in the changelog. The fields 0.7 and 0.8 added became optional
    # after 0.11.0, so that the schema describes every version 2 document.
    text = schema_text(version=2)

    assert hashlib.sha256(text.encode()).hexdigest() == (
        "368e74d0e93af05b9bfc849a3514e2a6547d4ccccb91ab12548f15714700e03c"
    )
    assert beehave.json_schema(version=2)["properties"]["version"]["const"] == 2
    assert beehave.json_schema(version=3) == SCHEMA_DATA


@pytest.mark.parametrize("release", V2_RELEASES)
def test_a_document_of_every_release_that_wrote_version_2_matches_its_schema(
    release: str,
) -> None:
    document = _released(release)
    version_2 = beehave.json_schema(version=2)

    assert document["version"] == 2
    assert schema_check.errors(document, version_2) == []
    assert schema_check.errors(document, schema_check.strict(version_2)) == []


def test_the_kept_documents_show_what_version_2_gained() -> None:
    def fields(release: str) -> set[str]:
        document = _released(release)
        terms = [t for e in document["edges"] for alternative in e["guard"] for t in alternative]
        actions = [n for n in document["nodes"] if n["kind"] == "action"]
        assert terms
        assert actions
        return set(document) | set.union(*map(set, terms)) | set.union(*map(set, actions))

    added = {field for names in ADDED_IN_V2.values() for field in names}
    assert not fields("0.5.0") & added
    assert not fields("0.6.0") & added
    assert fields("0.7.0") & added == set(ADDED_IN_V2["0.7.0"])
    for release in ("0.8.0", "0.9.0", "0.10.0"):
        assert fields(release) & added == added


def test_the_fields_version_2_gained_are_optional_and_still_checked() -> None:
    version_2 = beehave.json_schema(version=2)
    document = _released("0.10.0")
    term = next(a[0] for e in document["edges"] for a in e["guard"] if a)

    document["phase_view"] = "none"
    document["nodes"][1]["operator"] = "Landing"
    term["text"] = 3
    term["operator_label"] = 3

    found = "\n".join(schema_check.errors(document, version_2))
    for where in ("$.phase_view", "$.nodes[1].operator", ".text", ".operator_label"):
        assert where in found


def test_a_version_2_document_is_refused_by_the_version_3_schema() -> None:
    document = json.loads(RELEASED_V2.read_text(encoding="utf-8"))

    found = schema_check.errors(document, SCHEMA_DATA)

    assert "$.version: 2 is not 3" in found
    assert "$: 'regions' is missing" in found
    assert "$.edges[0]: 'branch' is missing" in found
    assert "$.nodes[0]: 'region' is missing" in found


def test_a_version_3_document_is_refused_by_the_version_2_schema() -> None:
    # What the promise of version 2 says: a closed list that gains a value is
    # a new version. A reader of version 2 refuses the document by its
    # version, before it meets an outcome or a kind it does not know.
    document = _document(EXAMPLES / "aerial" / "drone_mission.xml", config=True)
    version_2 = beehave.json_schema(version=2)

    found = schema_check.errors(document, version_2)

    assert "$.version: 3 is not 2" in found
    assert any("'halted' is not one of" in line for line in found)


def test_unknown_schema_version_is_an_error() -> None:
    with pytest.raises(beehave.BeehaveError, match="no schema for version 1 of 'action-graph'"):
        beehave.json_schema(version=1)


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
    # Version 3 is published with all of it, so a reader may rely on each field.
    document = _document(EXAMPLES / "aerial" / "drone_mission.xml", config=True)

    assert set(SCHEMA_DATA["required"]) == set(document)
    definitions = SCHEMA_DATA["definitions"]
    assert set(definitions["guard_term"]["required"]) == set(document["edges"][0]["guard"][0][0])
    assert set(definitions["edge"]["required"]) == set(document["edges"][0])
    assert set(definitions["phase_edge"]["required"]) == set(document["phase_view"]["edges"][0])
    assert set(definitions["phase_view"]["required"]) == set(document["phase_view"])
    assert set(definitions["node"]["required"]) == set(document["nodes"][0])
    assert set(definitions["node"]["required"]) | set(definitions["node"]["then"]["required"]) == (
        set(document["nodes"][1])
    )
    phase = next(n for n in document["phase_view"]["nodes"] if n["kind"] == "phase")
    assert set(definitions["phase_node"]["required"]) | set(
        definitions["phase_node"]["then"]["required"]
    ) == set(phase)
    hard = _hard_document()
    assert set(definitions["region"]["required"]) == set(hard["regions"][0])
    region = next(n for n in hard["nodes"] if n["kind"] == "parallel")
    assert set(region) == set(document["nodes"][1])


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

    assert "$.version: 1 is not 3" in found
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
    # Three phases split most parallel regions between phases; one phase puts
    # every region inside a visit.
    types = sorted({v.type or "" for v in graph.actions})
    for phases in (3, 1):
        phased = replace(
            graph,
            vertices=tuple(
                replace(v, operator=beehave.Operator(phase=f"P{types.index(v.type) % phases}"))
                if v.kind is beehave.VertexKind.ACTION and v.type is not None
                else v
                for v in graph.vertices
            ),
        )

        document = to_dict(phased)

        _assert_valid(document)
        assert (document["phase_view"] is None) == (not graph.actions)
        if graph.actions:
            inside = [r for n in document["phase_view"]["nodes"] for r in n.get("regions", [])]
            alone = document["phase_view"]["regions"]
            assert sorted(inside + alone) == sorted(r["id"] for r in document["regions"])
            if phases == 1:
                assert alone == []


def test_a_guard_with_alternatives_matches_the_schema() -> None:
    files = (PUBLIC / "v4/auto-apms/auto_apms_mission/config/orchestrator_base.xml",)
    simplified, raw = _document(*files), _document(*files, simplify=False)

    assert (len(simplified["edges"]), len(raw["edges"])) == EDGES_APMS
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


# ------------------------------- loops, halted transitions and regions ---

HARD_MODEL = (
    "<TreeNodesModel>"
    + "".join(f'<Condition ID="{name}"/>' for name in ("BatteryCritical", "Ready", "Seen"))
    + "</TreeNodesModel>"
)
HARD_TREES = {
    "failsafe-retry-region": (
        '<ReactiveFallback name="failsafe">'
        "<ReactiveSequence><BatteryCritical/><LandNow/></ReactiveSequence>"
        "<Sequence>"
        '<RetryUntilSuccessful num_attempts="3"><TakeOff/></RetryUntilSuccessful>'
        '<Parallel name="search" success_threshold="1" failure_threshold="2">'
        "<Scan/>"
        "<Sequence><Seen/><Track/></Sequence>"
        "</Parallel>"
        '<Timeout msec="100"><Land/></Timeout>'
        "</Sequence>"
        "</ReactiveFallback>"
    ),
    "nested-regions": (
        '<Parallel name="outer" success_threshold="2" failure_threshold="1">'
        '<Parallel name="inner" success_threshold="2" failure_threshold="1">'
        "<Scan/><Track/></Parallel>"
        '<Repeat num_cycles="2"><Sequence><TakeOff/><Land/></Sequence></Repeat>'
        "</Parallel>"
    ),
    "loop-without-exit": (
        "<Sequence><TakeOff/>"
        '<KeepRunningUntilFailure><ReactiveSequence name="watch"><Ready/><Scan/>'
        "</ReactiveSequence></KeepRunningUntilFailure>"
        "<Land/></Sequence>"
    ),
    "memory-sequence-under-retry": (
        '<RetryUntilSuccessful num_attempts="-1">'
        "<SequenceStar><TakeOff/><Scan/><Land/></SequenceStar>"
        "</RetryUntilSuccessful>"
    ),
}
HARD_ONTOLOGY = {
    "phases": ["Takeoff", "Search", "Land"],
    "actions": {
        "TakeOff": {"label": "Taking off", "phase": "Takeoff"},
        "Scan": {"label": "Scanning", "phase": "Search"},
        "Track": {"label": "Tracking", "phase": "Land"},
        "Land": {"label": "Landing", "phase": "Land"},
        "LandNow": {"label": "Emergency landing", "phase": "Land"},
        "Parallel": "Searching",
    },
    "conditions": {"BatteryCritical": "battery critical"},
}
SAME_PHASE = {
    "actions": {name: {"phase": "Mission"} for name in ("TakeOff", "Scan", "Track", "Land")}
}
EDGES_APMS = (32, 37)
"""Merged and raw transitions of the orchestrator tree, which has reactive nodes."""


def _hard_document(
    name: str = "failsafe-retry-region", ontology: Any = HARD_ONTOLOGY, simplify: bool = True
) -> dict[str, Any]:
    config = config_from_dict({"ontology": ontology} if ontology else {})
    document = beehave.parse_string(
        tree_xml(HARD_TREES[name], extra=HARD_MODEL), config=config, source="hard.xml"
    )
    flat = beehave.flatten(document)
    graph = beehave.build_graph(flat)
    graph = beehave.simplify_guards(graph) if simplify else graph
    return to_dict(beehave.apply_ontology(graph, flat, config.ontology))


@pytest.mark.parametrize("name", HARD_TREES)
@pytest.mark.parametrize(
    "ontology", [None, HARD_ONTOLOGY, SAME_PHASE], ids=["plain", "split", "one-phase"]
)
@GUARDS
def test_loops_halted_transitions_and_regions_match_the_schema(
    name: str, ontology: Any, simplify: bool
) -> None:
    document = _hard_document(name, ontology, simplify)

    _assert_valid(document)
    assert (document["phase_view"] is not None) == bool(ontology)


def test_the_hard_document_has_what_version_3_added() -> None:
    document = _hard_document()

    assert {edge["outcome"] for edge in document["edges"]} == {None, "success", "failure", "halted"}
    assert {node["kind"] for node in document["nodes"]} >= {
        "parallel",
        "branch_success",
        "branch_failure",
    }
    assert [edge["branch"] for edge in document["edges"] if edge["branch"] is not None] == [0, 1, 1]
    assert any(edge["from"] == edge["to"] for edge in document["edges"])  # the retry
    (region,) = document["regions"]
    assert region == {
        "id": "r1",
        "kind": "parallel",
        "branches": 2,
        "success": 1,
        "failure": 2,
        "waits_for_all": False,
        "nodes": ["a3", "a4", "r1_success", "r1_failure"],
    }
    view = document["phase_view"]
    assert view["regions"] == ["r1"]  # Scan is in Search, Track in Land
    assert {node["kind"] for node in view["nodes"]} >= {"phase", "parallel", "branch_success"}
    assert {edge["outcome"] for edge in view["edges"]} == {None, "success", "failure", "halted"}
    assert [e["branch"] for e in view["edges"] if e["branch"] is not None] == [0, 1, 1]
    assert document["diagnostics"][0]["code"] == "approximated"
    assert document["diagnostics"][0]["location"] == {"file": "hard.xml", "line": 1}


def test_a_region_inside_one_phase_is_listed_by_its_visit() -> None:
    view = _hard_document("nested-regions", SAME_PHASE)["phase_view"]

    (phase,) = [node for node in view["nodes"] if node["kind"] == "phase"]
    assert phase["regions"] == ["r1", "r2"]
    assert view["regions"] == []
    assert [node["kind"] for node in view["nodes"]] == ["start", "phase", "success", "failure"]


# ------------------------------------------------- the schema says no too ---


def _broken_base() -> dict[str, Any]:
    document = _document(EXAMPLES / "aerial" / "drone_mission.xml", config=True)
    located = {
        "code": "approximated",
        "severity": "warning",
        "message": "an approximation",
        "node_type": "Timeout",
        "location": {"file": "t.xml", "line": 12},
    }
    document["diagnostics"].insert(0, located)
    assert schema_check.errors(document, STRICT) == []
    return document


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
    (["version"], 1, "is not 3"),
    (["version"], 2, "is not 3"),
    (["version"], True, "is not 3"),
    (["guards"], ..., "'guards' is missing"),
    (["guards"], "minimal", "is not one of"),
    (["graph_hash"], "md5:abc", "does not match"),
    (["tree_hash"], 7, "matches 0 of the 2 alternatives"),
    (["nodes"], ..., "'nodes' is missing"),
    (["nodes", 0, "kind"], "phase", "is not one of"),
    (["nodes", 0, "region"], ..., "'region' is missing"),
    (["nodes", 1, "region"], 1, "is not of type"),
    (["nodes", 1, "type"], ..., "'type' is missing"),
    (["nodes", 1, "ports"], {"altitude": 3}, "is not of type string"),
    (["nodes", 1, "notes"], "retry", "is not of type array"),
    (["nodes", 1, "tree_node", "uid"], 0, "matches 0 of the 2 alternatives"),
    (["nodes", 1, "operator"], {"label": "x"}, "matches 0 of the 2 alternatives"),
    (["edges", 0, "outcome"], 7, "is not of type"),
    (["edges", 0, "outcome"], ..., "'outcome' is missing"),
    (["edges", 0, "branch"], ..., "'branch' is missing"),
    (["edges", 0, "branch"], -1, "is less than 0"),
    (["edges", 0, "branch"], "first", "is not of type"),
    (["regions"], ..., "'regions' is missing"),
    (["regions"], None, "is not of type array"),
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
    (["diagnostics", 0, "location"], {"file": "t.xml", "line": "12"}, "matches 0 of the 2"),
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
    (["phase_view", "edges", 0, "branch"], ..., "matches 0 of the 2 alternatives"),
    (["phase_view", "edges", 0, "outcome"], 1, "matches 0 of the 2 alternatives"),
    (["phase_view", "regions"], ..., "matches 0 of the 2 alternatives"),
    (["phase_view", "nodes", 1, "regions"], ..., "matches 0 of the 2 alternatives"),
]

# The same, on a document with loops, halted transitions and regions.
BROKEN_HARD: list[tuple[list[str | int], Any, str]] = [
    (["regions", 0, "kind"], "sequence", "is not one of"),
    (["regions", 0, "branches"], 0, "is less than 1"),
    (["regions", 0, "success"], ..., "'success' is missing"),
    (["regions", 0, "failure"], "1", "is not of type integer"),
    (["regions", 0, "waits_for_all"], 0, "is not of type boolean"),
    (["regions", 0, "nodes"], ["a1", 2], "is not of type string"),
    (["regions", 0, "id"], ..., "'id' is missing"),
    (["phase_view", "regions"], "r1", "matches 0 of the 2 alternatives"),
    (["phase_view", "nodes", 1, "kind"], "region", "matches 0 of the 2 alternatives"),
]


@pytest.mark.parametrize(("path", "value", "message"), BROKEN, ids=[str(b[0]) for b in BROKEN])
def test_schema_refuses_a_broken_document(path: list[str | int], value: Any, message: str) -> None:
    broken = _break(_broken_base(), path, value)

    found = schema_check.errors(broken, SCHEMA_DATA)

    assert found, "the published schema accepted a broken document"
    assert any(message in line for line in found), found


@pytest.mark.parametrize(
    ("path", "value", "message"), BROKEN_HARD, ids=[str(b[0]) for b in BROKEN_HARD]
)
def test_schema_refuses_a_broken_document_with_regions(
    path: list[str | int], value: Any, message: str
) -> None:
    broken = _break(_hard_document(), path, value)

    found = schema_check.errors(broken, SCHEMA_DATA)

    assert found, "the published schema accepted a broken document"
    assert any(message in line for line in found), found


def test_a_parallel_node_needs_everything_an_action_has() -> None:
    document = _hard_document()
    index = next(i for i, n in enumerate(document["nodes"]) if n["kind"] == "parallel")

    for name in ("type", "ports", "notes", "subtrees", "location", "tree_node", "operator"):
        found = schema_check.errors(_break(document, ["nodes", index, name], ...), SCHEMA_DATA)
        assert found == [f"$.nodes[{index}]: '{name}' is missing"]


def test_an_outcome_added_later_is_let_through() -> None:
    # `outcome` is an open list in version 3 (ADR 0021): a reader must not
    # take a transition whose outcome it does not know, and need not refuse
    # the document.
    document = _document(EXAMPLES / "aerial" / "drone_mission.xml", config=True)
    document["edges"][0]["outcome"] = "preempted"
    document["phase_view"]["edges"][0]["outcome"] = "preempted"

    assert schema_check.errors(document, STRICT) == []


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
    broken = _break(_broken_base(), path, value)

    assert list(jsonschema.Draft7Validator(SCHEMA_DATA).iter_errors(broken))


@pytest.mark.parametrize(
    ("path", "value", "message"), BROKEN_HARD, ids=[str(b[0]) for b in BROKEN_HARD]
)
def test_jsonschema_agrees_on_broken_documents_with_regions(
    path: list[str | int], value: Any, message: str
) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    broken = _break(_hard_document(), path, value)

    assert list(jsonschema.Draft7Validator(SCHEMA_DATA).iter_errors(broken))


@pytest.mark.parametrize("name", HARD_TREES)
def test_jsonschema_agrees_on_loops_halted_transitions_and_regions(name: str) -> None:
    jsonschema = pytest.importorskip("jsonschema")

    validator = jsonschema.Draft7Validator(STRICT)

    assert [e.message for e in validator.iter_errors(_hard_document(name))] == []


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


def test_schema_command_prints_an_older_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schema", "--document-version", "2"]) == 0

    assert capsys.readouterr().out == schema_text(version=2)


def test_schema_command_refuses_an_unknown_name() -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["schema", "nope"])

    assert exit_info.value.code == 2
