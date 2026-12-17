"""The HTML viewer: what Python generates, embeds and escapes.

The page's script needs a browser; `tests/integration/test_viewer_browser.py`
runs it where one is installed. Here we check the file itself: it is
self-contained, it carries the graph document unchanged, and no string of a
tree can break out of the data block.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from html.parser import HTMLParser
from importlib.resources import files
from typing import TYPE_CHECKING, Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

import beehave
from beehave.cli import main
from beehave.config import load_config
from beehave.render import theme
from beehave.render.html import embed_json
from beehave.render.json import to_dict
from tests.conftest import EXAMPLES

if TYPE_CHECKING:
    from pathlib import Path

HOSTILE = "</script><script>alert(1)</script><img src=x onerror=alert(2)><!--"


class _Page(HTMLParser):
    """Collects the tags of a page and the text of its <script>, <style> and <title>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.text: dict[str, list[str]] = {"script": [], "style": [], "title": []}
        self._open: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))
        if tag in self.text:
            self._open = tag
            self.text[tag].append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == self._open:
            self._open = None

    def handle_data(self, data: str) -> None:
        if self._open:
            self.text[self._open][-1] += data


def _parse(page: str) -> _Page:
    parser = _Page()
    parser.feed(page)
    parser.close()
    return parser


def _data(page: str) -> Any:
    return json.loads(_parse(page).text["script"][0])


def _graph(body: str, ontology: beehave.Ontology, tree_id: str = "Main") -> beehave.ActionGraph:
    xml = (
        f'<root main_tree_to_execute="{tree_id}"><BehaviorTree ID="{tree_id}">{body}'
        "</BehaviorTree></root>"
    )
    flat = beehave.flatten(beehave.parse_string(xml, source="t.xml"))
    return beehave.apply_ontology(beehave.build_graph(flat), flat, ontology)


@pytest.fixture
def drone(monkeypatch: pytest.MonkeyPatch) -> beehave.ActionGraph:
    monkeypatch.chdir(EXAMPLES)
    return beehave.analyze("aerial/drone_mission.xml", config=load_config("beehave.yaml")).graph


# ------------------------------------------------------------- the page ---


def test_page_embeds_the_graph_document_unchanged(drone: beehave.ActionGraph) -> None:
    page = beehave.to_html(drone)

    assert page.startswith("<!DOCTYPE html>\n")
    assert _data(page) == to_dict(drone)
    assert _data(page)["phase_view"]["nodes"][1]["label"] == "Takeoff"


def test_page_is_deterministic(drone: beehave.ActionGraph) -> None:
    assert beehave.to_html(drone) == beehave.to_html(drone)


def test_page_is_self_contained(drone: beehave.ActionGraph) -> None:
    page = beehave.to_html(drone)
    parsed = _parse(page)

    # Two scripts (the data, then the code), one style sheet, and nothing fetched.
    scripts = [attrs for tag, attrs in parsed.tags if tag == "script"]
    assert scripts == [{"type": "application/json", "id": "beehave-graph"}, {}]
    for tag, attrs in parsed.tags:
        assert tag not in {"link", "img", "iframe", "object", "embed", "base", "form"}, tag
        assert not {"src", "href", "srcset", "action", "style"} & attrs.keys(), (tag, attrs)
        assert not [name for name in attrs if name.startswith("on")], (tag, attrs)
    assert "url(" not in page
    assert "@import" not in page
    assert "fetch(" not in page
    assert "XMLHttpRequest" not in page
    # The only addresses are XML namespace names, which are not fetched, and
    # whatever the tree's own strings say inside the data block.
    code = parsed.text["style"][0] + parsed.text["script"][1]
    assert set(re.findall(r"https?://[^\s\"']+", code)) == {"http://www.w3.org/2000/svg"}


def test_page_policy_allows_only_its_own_style_and_script(drone: beehave.ActionGraph) -> None:
    parsed = _parse(beehave.to_html(drone))
    policy = next(
        attrs["content"]
        for tag, attrs in parsed.tags
        if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"
    )

    def digest(text: str) -> str:
        return "sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()

    assert policy == (
        "default-src 'none'; "
        f"style-src '{digest(parsed.text['style'][0])}'; "
        f"script-src '{digest(parsed.text['script'][1])}'"
    )


def test_page_uses_the_brand_tokens_of_the_theme(drone: beehave.ActionGraph) -> None:
    style = _parse(beehave.to_html(drone)).text["style"][0]

    for colour in (
        theme.INK,
        theme.PAPER,
        theme.PAPER_TEXT,
        theme.LEAF,
        theme.CINNABAR,
        theme.PRUSSIAN,
    ):
        assert colour in style


def test_page_exposes_the_documented_api(drone: beehave.ActionGraph) -> None:
    script = _parse(beehave.to_html(drone)).text["script"][1]
    api = script[script.index("window.beehaveViewer = {") :]

    for name in ("setStatus", "setTerminal", "reset", "receive", "graphHash"):
        assert re.search(rf"\b{name}:", api), name
    assert 'window.addEventListener("message"' in script
    assert "innerHTML" not in script
    assert "outerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "document.write" not in script
    assert "eval(" not in script


def test_assets_are_package_data() -> None:
    folder = files("beehave") / "viewer"

    assert sorted(item.name for item in folder.iterdir()) == [
        "template.html",
        "viewer.css",
        "viewer.js",
    ]


def test_labels_choose_the_names_the_page_starts_with(drone: beehave.ActionGraph) -> None:
    def start(page: str) -> str | None:
        return _parse(page).tags[0][1]["data-labels"]

    assert start(beehave.to_html(drone)) == "operator"
    assert start(beehave.to_html(drone, labels="node")) == "node"
    assert (
        start(beehave.to_html(drone, labels=beehave.Labels.OPERATOR, view="actions")) == "operator"
    )
    with pytest.raises(ValueError, match="not a valid Labels"):
        beehave.to_html(drone, labels="<script>")
    with pytest.raises(ValueError, match="not a valid View"):
        beehave.to_html(drone, view="nope")


def test_a_graph_without_phases_has_no_page() -> None:
    graph = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml").graph

    with pytest.raises(beehave.BeehaveError, match="has no phases"):
        beehave.to_html(graph)


# ------------------------------------------------------------- escaping ---


def test_hostile_strings_stay_inside_the_data_block() -> None:
    # A node name, a port value, a tree ID, a label and a phase that all try
    # to close the data block and start a script of their own.
    attribute = HOSTILE.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    ontology = beehave.Ontology(
        actions={"A": beehave.OntologyEntry(label=HOSTILE, phase=HOSTILE, target=HOSTILE)},
        conditions={"C": beehave.OntologyEntry(label=HOSTILE)},
    )
    graph = _graph(
        f'<Sequence><Condition ID="C" name="{attribute}"/>'
        f'<A name="{attribute}" port="{attribute}"/></Sequence>',
        ontology,
        tree_id=attribute,
    )
    assert graph.tree == HOSTILE
    assert graph.actions[0].ports == {"port": HOSTILE}

    page = beehave.to_html(graph)
    parsed = _parse(page)

    assert page.count("<script") == 2
    assert page.count("</script>") == 2
    assert "onerror" not in {name for _, attrs in parsed.tags for name in attrs}
    assert [tag for tag, _ in parsed.tags if tag in {"img", "iframe"}] == []
    assert len(parsed.text["script"]) == 2
    # The strings are all still there, as data.
    data = json.loads(parsed.text["script"][0])
    assert data == to_dict(graph)
    assert data["tree"] == HOSTILE
    assert data["nodes"][1]["operator"]["label"] == HOSTILE
    assert data["phase_view"]["nodes"][1]["label"] == HOSTILE
    assert data["edges"][0]["guard"][0][0]["operator_label"] == HOSTILE
    # And the title is text.
    assert parsed.text["title"] == [f"{HOSTILE} · Beehave phase view"]
    assert "<title>&lt;/script&gt;" in page


def test_a_string_that_looks_like_a_placeholder_is_left_alone() -> None:
    entry = beehave.OntologyEntry(phase="{{js}}", kind="{{data}}")
    graph = _graph("<A/>", beehave.Ontology(actions={"A": entry}))

    page = beehave.to_html(graph)

    assert _data(page)["nodes"][1]["operator"] == {
        "label": None,
        "phase": "{{js}}",
        "kind": "{{data}}",
        "target": None,
    }
    assert page.count("window.beehaveViewer = {") == 1


def test_embedded_json_has_no_character_that_html_reads() -> None:
    text = embed_json({"a": "</script>", "b": "<!-- & -->", "c": "line\u2028sep\u2029"})

    assert text == (
        '{"a":"\\u003c/script\\u003e","b":"\\u003c!-- \\u0026 --\\u003e",'
        '"c":"line\\u2028sep\\u2029"}'
    )


@given(st.recursive(st.text(), lambda inner: st.lists(inner) | st.dictionaries(st.text(), inner)))
def test_embedded_json_reads_back_as_the_same_data(data: Any) -> None:
    text = embed_json(data)

    assert not set(text) & {"<", ">", "&", "\u2028", "\u2029"}
    assert json.loads(text) == data


def test_non_ascii_labels_survive() -> None:
    graph = _graph(
        "<A/>",
        beehave.Ontology(
            actions={"A": beehave.OntologyEntry(label="Décollage ×3 🚁", phase="Vol")}
        ),
    )

    assert _data(beehave.to_html(graph))["nodes"][1]["operator"]["label"] == "Décollage ×3 🚁"


# ------------------------------------------------------------------- CLI ---


def test_cli_writes_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(EXAMPLES)
    out = tmp_path / "view.html"

    assert main(["graph", "aerial/drone_mission.xml", "-f", "html", "-o", str(out), "-q"]) == 0

    page = out.read_text(encoding="utf-8")
    assert capsys.readouterr().out == ""
    assert _parse(page).tags[0] == ("html", {"lang": "en", "data-labels": "operator"})
    assert _data(page)["tree"] == "DroneMission"


def test_cli_labels_node_starts_the_page_with_node_names(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(EXAMPLES)

    assert main(["graph", "aerial/drone_mission.xml", "-f", "html", "--labels", "node", "-q"]) == 0

    assert '<html lang="en" data-labels="node">' in capsys.readouterr().out


def test_cli_html_needs_phases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    drone = str(EXAMPLES / "aerial" / "drone_mission.xml")

    assert main(["graph", drone, "-f", "html", "-q"]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "the phase view needs an ontology, and no beehave.yaml was found" in captured.err


def test_cli_html_reports_unphased_actions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "beehave.yaml"
    config.write_text("ontology:\n  actions:\n    Arm: {phase: Takeoff}\n", encoding="utf-8")
    drone = str(EXAMPLES / "aerial" / "drone_mission.xml")

    assert main(["graph", drone, "-f", "html", "-c", str(config)]) == 0

    captured = capsys.readouterr()
    assert "[phase-unphased]" in captured.err
    assert _data(captured.out)["phase_view"]["unphased"][0] == "a1"


# ------------------------------------------------- who may send events ---


def test_a_page_takes_events_from_any_window_unless_told_an_origin(
    drone: beehave.ActionGraph,
) -> None:
    assert _parse(beehave.to_html(drone)).tags[0] == (
        "html",
        {"lang": "en", "data-labels": "operator"},
    )


@pytest.mark.parametrize(
    ("given", "written"),
    [
        ("https://gcs.example", "https://gcs.example"),
        ("HTTPS://GCS.Example:443", "https://gcs.example"),
        ("http://localhost:8080", "http://localhost:8080"),
        ("http://localhost:80", "http://localhost"),
        ("https://gcs.example:8443", "https://gcs.example:8443"),
        ("http://[::1]:8080", "http://[::1]:8080"),
        ("app://ground-control", "app://ground-control"),
    ],
)
def test_the_allowed_origin_is_written_the_way_a_browser_reports_it(
    given: str, written: str, drone: beehave.ActionGraph
) -> None:
    page = beehave.to_html(drone, allowed_origin=given)

    assert _parse(page).tags[0] == (
        "html",
        {"lang": "en", "data-labels": "operator", "data-allowed-origin": written},
    )


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "null",
        "",
        "gcs.example",
        "https://",
        "https://gcs.example/",
        "https://gcs.example/view",
        "https://gcs.example?x=1",
        "https://gcs.example#x",
        "https://user@gcs.example",
        "https://gcs.example:port",
        " https://gcs.example",
        "file:///home/me/host.html",
        "file://host",
        'https://gcs.example"><script>',
        "https://gcs.example onload=x",
        "https://gcs.exämple",
    ],
)
def test_what_is_not_an_origin_is_refused(origin: str, drone: beehave.ActionGraph) -> None:
    with pytest.raises(ValueError, match=r"is not an origin; write it like https://gcs\.example"):
        beehave.to_html(drone, allowed_origin=origin)


def test_the_policy_still_matches_a_page_with_an_allowed_origin(
    drone: beehave.ActionGraph,
) -> None:
    plain = _parse(beehave.to_html(drone))
    parsed = _parse(beehave.to_html(drone, allowed_origin="https://gcs.example"))

    # The origin is data on the root element: the script and its hash are the same.
    assert parsed.text["script"][1] == plain.text["script"][1]
    assert [a for t, a in parsed.tags if t == "meta"] == [a for t, a in plain.tags if t == "meta"]


def test_the_script_checks_who_sent_an_event_and_draws_once_per_frame(
    drone: beehave.ActionGraph,
) -> None:
    script = _parse(beehave.to_html(drone)).text["script"][1]

    assert 'getAttribute("data-allowed-origin")' in script
    assert "event.origin !== allowedOrigin || event.source !== window.parent" in script
    assert 'allowedOrigin === null ? "*" : allowedOrigin' in script
    assert "requestAnimationFrame" in script


def test_cli_allowed_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(EXAMPLES)
    out = tmp_path / "view.html"
    args = ["graph", "aerial/drone_mission.xml", "-q", "-o", str(out)]

    assert main([*args, "-f", "html", "--allowed-origin", "https://GCS.example"]) == 0
    assert _parse(out.read_text(encoding="utf-8")).tags[0][1]["data-allowed-origin"] == (
        "https://gcs.example"
    )
    for bad in (["-f", "html", "--allowed-origin", "*"], ["--allowed-origin", "https://a.example"]):
        with pytest.raises(SystemExit) as info:
            main([*args, *bad])
        assert info.value.code == 2
    err = capsys.readouterr().err
    assert "'*' is not an origin" in err
    assert "--allowed-origin only applies to -f html" in err
