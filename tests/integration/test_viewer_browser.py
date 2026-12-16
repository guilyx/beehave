"""The HTML viewer in a real browser.

Skipped unless Playwright and a Chromium build are installed; they are not
part of the test dependencies. Run it after changing
`src/beehave/viewer/viewer.js`::

    pip install playwright && playwright install chromium
    pytest tests/integration/test_viewer_browser.py

The page is opened from disk, driven through `window.beehaveViewer` and
through `postMessage`, and must never log an error or ask for the network.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

import beehave
from beehave.config import load_config
from tests.conftest import EXAMPLES, FIXTURES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

sync_api = pytest.importorskip("playwright.sync_api")

HOSTILE = "</script><script>window.pwned=1</script><img src=x onerror=window.pwned=2>"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with sync_api.sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch()
        except sync_api.Error as error:  # pragma: no cover - depends on the machine
            pytest.skip(f"no Chromium for Playwright: {error}")
        yield chromium
        chromium.close()


@pytest.fixture(scope="module")
def drone_page(tmp_path_factory: pytest.TempPathFactory) -> Path:
    config = load_config(EXAMPLES / "beehave.yaml")
    graph = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml", config=config).graph
    path = tmp_path_factory.mktemp("viewer") / "view.html"
    path.write_text(beehave.to_html(graph), encoding="utf-8")
    return path


def _watched(browser: Any, problems: list[str]) -> Any:
    tab = browser.new_page()
    tab.on("pageerror", lambda error: problems.append(f"error: {error}"))
    tab.on("console", lambda m: problems.append(f"{m.type}: {m.text}") if m.type == "error" else 0)
    tab.on("request", lambda r: None if r.url.startswith("file:") else problems.append(r.url))
    return tab


@pytest.fixture
def page(browser: Any, drone_page: Path) -> Iterator[Any]:
    problems: list[str] = []
    tab = _watched(browser, problems)
    tab.goto(drone_page.as_uri())
    yield tab
    assert problems == []
    tab.close()


@pytest.fixture
def show(browser: Any, tmp_path: Path) -> Iterator[Callable[[beehave.ActionGraph], Any]]:
    """Open the page of any graph; it must not log an error or ask for the network either."""
    problems: list[str] = []
    tabs: list[Any] = []

    def open_page(graph: beehave.ActionGraph) -> Any:
        path = tmp_path / f"view{len(tabs)}.html"
        path.write_text(beehave.to_html(graph), encoding="utf-8")
        tab = _watched(browser, problems)
        tab.goto(path.as_uri())
        tabs.append(tab)
        return tab

    yield open_page
    assert problems == []
    for tab in tabs:
        tab.close()


CHECKS = (
    '<TreeNodesModel><Condition ID="C"/><Condition ID="E"/><Condition ID="G"/></TreeNodesModel>'
)
LABELS = beehave.Ontology(
    actions={
        "A": beehave.OntologyEntry(label="Getting ready", phase="Prepare"),
        "B": beehave.OntologyEntry(label="Working", phase="Work"),
        "D": beehave.OntologyEntry(label="Working by hand", phase="Work"),
    },
    conditions={
        "C": beehave.OntologyEntry(label="door open"),
        "G": beehave.OntologyEntry(label="GPS OK", negated="no GPS"),
    },
)


def _graph(body: str, *, simplify: bool = True) -> beehave.ActionGraph:
    xml = f'<root main_tree_to_execute="Main"><BehaviorTree ID="Main">{body}</BehaviorTree>'
    flat = beehave.flatten(beehave.parse_string(f"{xml}{CHECKS}</root>"))
    graph = beehave.build_graph(flat)
    return beehave.apply_ontology(
        beehave.simplify_guards(graph) if simplify else graph, flat, LABELS
    )


def _arcs(tab: Any) -> list[str]:
    """The words on the arcs of the page, sorted."""
    return sorted(tab.locator(".link .guard").all_text_contents())


def _phase_edge_words(graph: beehave.ActionGraph, labels: str) -> list[str]:
    """What the text renderer writes for the guards of the phase view, sorted."""
    words = []
    for edge in beehave.phase_view(graph).edges:
        text = (
            edge.guard.format(lambda lit: lit.operator_label or str(lit))
            if labels == "operator"
            else str(edge.guard)
        )
        if not edge.exact:
            text = f"{text} and …" if text else "…"
        if text:
            words.append(text)
    return sorted(words)


def _events(*steps: str) -> str:
    lines = []
    for step in steps:
        action, status = step.split()
        lines.append(json.dumps({"action": action, "status": status}))
    return "\n".join(lines)


def _receive(tab: Any, message: object) -> Any:
    return tab.evaluate("(message) => window.beehaveViewer.receive(message)", message)


def _post(tab: Any, message: object) -> None:
    tab.evaluate(
        "(message) => document.getElementById('view').contentWindow.postMessage(message, '*')",
        message,
    )


def _classes(tab: Any, vertex: str) -> list[str]:
    return str(tab.get_attribute(f'.row[data-id="{vertex}"]', "class")).split()


def test_page_draws_the_phase_view(page: Any) -> None:
    assert page.text_content("#bh-title") == "DroneMission"
    assert page.locator(".row").count() == 9
    assert page.locator(".row.phase").count() == 6
    assert page.locator(".link").count() == 15
    assert "Not started" in page.text_content("#bh-now")
    assert page.evaluate("window.beehaveViewer.graphHash").startswith("sha256:")


def test_a_running_action_is_highlighted_with_what_comes_next(page: Any) -> None:
    accepted = page.evaluate("window.beehaveViewer.setStatus({action: 'a4', status: 'running'})")

    assert accepted is True
    # Its phase opened, the action is marked, and both ways out are emphasised.
    assert "is-running" in _classes(page, "a4")
    assert page.locator(".frame.has-running").count() == 1
    assert page.locator('.link.hot[data-from="a4"]').count() == 2
    now = page.text_content("#bh-now")
    assert "Flying to survey_point · Transit" in now
    assert "on success → Taking a picture · Search" in now
    assert "on failure → Flying home · Return" in now


def test_guards_are_part_of_what_comes_next(page: Any) -> None:
    _receive(page, _events("a3 running"))

    now = page.text_content("#bh-now")

    assert "on success, if battery OK for the survey → Flying to survey_point" in now
    assert "on success, if battery too low for the survey → Flying home" in now
    assert "on failure → FAILURE" in now


def test_unknown_events_are_refused_and_change_nothing(page: Any) -> None:
    results = page.evaluate(
        """[
            window.beehaveViewer.setStatus({action: "nope", status: "running"}),
            window.beehaveViewer.setStatus({action: "a4", status: "exploding"}),
            window.beehaveViewer.setStatus({action: "start", status: "running"}),
            window.beehaveViewer.setStatus(null),
            window.beehaveViewer.setTerminal("LANDED"),
            window.beehaveViewer.receive("not json"),
            window.beehaveViewer.receive({something: "else"}),
        ]"""
    )

    assert results == [False] * 7
    assert page.locator(".is-running").count() == 0
    assert "Not started" in page.text_content("#bh-now")


def test_a_failure_shows_the_fallback_path_that_was_taken(page: Any) -> None:
    steps = _events(
        "a2 running", "a2 success", "a3 running", "a3 success", "a4 running", "a4 failure",
        "a6 running",
    )  # fmt: skip

    assert _receive(page, steps) is True
    page.evaluate("window.beehaveViewer.expandAll(true)")

    assert "is-failure" in _classes(page, "a4")
    assert "is-success" in _classes(page, "a3")
    assert "is-running" in _classes(page, "a6")
    taken = page.locator(".link.taken")
    assert taken.count() == 4  # start→a2, a2→a3, a3→a4, a4 -failure→ a6
    assert page.locator('.link.taken[data-from="a4"] .edge.failure').count() == 1


def test_the_end_of_the_mission_and_reset(page: Any) -> None:
    _receive(page, _events("a10 running", "a10 success"))

    assert page.evaluate("window.beehaveViewer.setTerminal('SUCCESS')") is True
    assert "reached" in _classes(page, "success")
    assert "Mission ended" in page.text_content("#bh-now")
    assert "SUCCESS" in page.text_content("#bh-now")

    assert page.evaluate("window.beehaveViewer.reset()") is True
    assert page.locator(".reached, .is-success, .link.taken").count() == 0
    assert "Not started" in page.text_content("#bh-now")


def test_status_for_another_graph_is_not_shown(page: Any) -> None:
    other = {"action": "a4", "status": "running", "graph_hash": "sha256:" + "0" * 64}

    assert _receive(page, other) is False
    assert page.locator(".is-running").count() == 0
    assert page.is_visible("#bh-stale")
    assert "another version of this tree" in page.text_content("#bh-stale")
    # Nothing is shown until the hashes agree again.
    assert (
        page.evaluate("window.beehaveViewer.setStatus({action: 'a4', status: 'running'})") is False
    )

    mine = {
        "action": "a4",
        "status": "running",
        "graph_hash": page.evaluate("beehaveViewer.graphHash"),
    }
    assert _receive(page, mine) is True
    assert page.is_hidden("#bh-stale")
    assert page.locator(".is-running").count() == 1


def test_clicking_opens_a_phase_and_the_button_switches_names(page: Any) -> None:
    page.click('.row[data-id="p4"]')

    assert page.locator('.row.action[data-id="a7"]').count() == 1
    assert page.text_content('.row[data-id="a7"] .name') == "Looking for a landing spot"

    page.click("#bh-labels")

    assert page.text_content('.row[data-id="a7"] .name') == "FindLandingSpot"
    assert page.text_content("#bh-labels") == "Node names"

    page.click('.row[data-id="a7"]')

    assert "selected" in _classes(page, "a7")
    assert "on success → FlyToLandingSpot · Return" in page.text_content("#bh-now")

    page.focus('.row[data-id="p4"]')
    page.keyboard.press("Enter")

    assert page.locator('.row.action[data-id="a7"]').count() == 0


def test_an_iframe_host_drives_the_page_with_json_lines(browser: Any, drone_page: Path) -> None:
    host = drone_page.with_name("host.html")
    host.write_text(
        '<!DOCTYPE html><iframe id="view" src="view.html" width="900" height="700"></iframe>'
        "<script>window.ready = null;"
        'addEventListener("message", (m) => { if (m.data.beehave === "ready") ready = m.data; });'
        "</script>",
        encoding="utf-8",
    )
    tab = browser.new_page()
    tab.goto(host.as_uri())
    tab.wait_for_function("window.ready !== null")
    frame = tab.frame_locator("#view")

    assert tab.evaluate("window.ready.graph_hash").startswith("sha256:")
    _post(tab, _events("a2 running", "a2 success", "a3 running"))

    frame.locator('.row.is-running[data-id="a3"]').wait_for()
    _post(tab, {"terminal": "FAILURE"})
    frame.locator(".row.failure.reached").wait_for()
    _post(tab, {"reset": True})
    frame.locator(".row.is-running").wait_for(state="detached")
    tab.close()


def test_hostile_strings_are_drawn_as_text(browser: Any, tmp_path: Path) -> None:
    attribute = HOSTILE.replace("<", "&lt;").replace(">", "&gt;")
    xml = (
        '<root main_tree_to_execute="Main"><BehaviorTree ID="Main"><Sequence>'
        f'<Condition ID="C" name="{attribute}"/><A name="{attribute}"/><B/>'
        "</Sequence></BehaviorTree></root>"
    )
    flat = beehave.flatten(beehave.parse_string(xml))
    ontology = beehave.Ontology(
        actions={
            "A": beehave.OntologyEntry(label=HOSTILE, phase=HOSTILE),
            "B": beehave.OntologyEntry(phase="Other"),
        },
        conditions={"C": beehave.OntologyEntry(label=HOSTILE)},
    )
    graph = beehave.apply_ontology(beehave.build_graph(flat), flat, ontology)
    path = tmp_path / "hostile.html"
    path.write_text(beehave.to_html(graph), encoding="utf-8")
    tab = browser.new_page()
    dialogs: list[str] = []
    tab.on("dialog", lambda dialog: dialogs.append(dialog.message))

    tab.goto(path.as_uri())
    tab.evaluate("window.beehaveViewer.setStatus({action: 'a1', status: 'running'})")
    tab.click("#bh-labels")
    tab.evaluate("window.beehaveViewer.expandAll(false)")

    assert tab.evaluate("window.pwned") is None
    assert dialogs == []
    assert tab.locator("img").count() == 0
    assert tab.locator("script").count() == 2
    assert HOSTILE in tab.text_content("#bh-now")
    tab.close()


# ------------------------------------------- guards with alternatives ---

# B runs when the door is open, or E holds without GPS.
EITHER = "<Sequence><A/><Fallback><C/><Sequence><E/><Inverter><G/></Inverter></Sequence></Fallback><B/></Sequence>"  # noqa: E501
# After A, if E: C picks B or D, both in the phase Work.
TWO_WAYS = "<Sequence><A/><E/><Fallback><Sequence><C/><B/></Sequence><D/></Fallback></Sequence>"


@pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])
def test_a_guard_with_alternatives_is_written_like_the_text_output(
    show: Callable[[beehave.ActionGraph], Any], simplify: bool
) -> None:
    graph = _graph(EITHER, simplify=simplify)
    assert "Prepare --[success and (door open or (E and no GPS))]--> Work" in beehave.to_text(
        graph, view="phases", labels="operator"
    )
    tab = show(graph)

    # Operator labels inside the alternatives; a term without one keeps its name.
    assert _arcs(tab) == _phase_edge_words(graph, "operator")
    assert "door open or (E and no GPS)" in _arcs(tab)
    assert "not door open and (not E or GPS OK)" not in _arcs(tab)

    tab.click("#bh-labels")

    assert _arcs(tab) == _phase_edge_words(graph, "node")
    assert "C or (E and not G)" in _arcs(tab)
    assert "(not C and not E) or (not C and G)" in _arcs(tab)


def test_what_comes_next_says_the_whole_formula(
    show: Callable[[beehave.ActionGraph], Any],
) -> None:
    tab = show(_graph(EITHER))

    tab.evaluate("window.beehaveViewer.setStatus({action: 'a1', status: 'running'})")
    now = tab.text_content("#bh-now")

    assert "on success, if door open or (E and no GPS) → Working · Work" in now
    assert "on success, if (not door open and not E) or (not door open and GPS OK) → FAILURE" in now
    assert "on failure → FAILURE" in now


def test_a_half_open_view_of_merged_edges_shows_each_guard_as_it_is(
    show: Callable[[beehave.ActionGraph], Any],
) -> None:
    graph = _graph(TWO_WAYS)
    tab = show(graph)
    tab.evaluate("window.beehaveViewer.setLabels('node')")

    # Closed: the document's phase edge. The mission goes on to Work when E holds.
    assert "E" in _arcs(tab)
    assert tab.locator(".link").count() == len(beehave.phase_view(graph).edges)

    # Work open: one arc per transition, each with its own guard.
    tab.click('.row[data-id="p2"]')
    assert [words for words in _arcs(tab) if words.startswith("E")] == ["E and C", "E and not C"]

    # Prepare open, Work closed: two transitions on one arc. The page does not
    # simplify; it shows the term both have and says there is more.
    tab.evaluate("window.beehaveViewer.expandAll(false)")
    tab.click('.row[data-id="p1"]')
    assert "E and …" in _arcs(tab)
    assert "E" not in _arcs(tab)

    tab.click('.row[data-id="a1"]')
    now = tab.text_content("#bh-now")
    assert "on success, if E and C → B · Work" in now
    assert "on success, if E and not C → D · Work" in now


def test_a_half_open_view_of_raw_edges_claims_nothing_they_do_not_share(
    show: Callable[[beehave.ActionGraph], Any],
) -> None:
    graph = _graph(EITHER, simplify=False)
    tab = show(graph)
    tab.evaluate("window.beehaveViewer.setLabels('node')")
    assert "C or (E and not G)" in _arcs(tab)

    # Prepare open: the two ways into Work (C; not C and E and not G) share no term.
    tab.click('.row[data-id="p1"]')

    # To Work it says only that there is more; the two ways to FAILURE share `not C`.
    assert [words for words in _arcs(tab) if "…" in words] == ["not C and …", "…"]


@pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])
def test_a_tree_whose_edges_are_merged_is_drawn_from_either_document(
    show: Callable[[beehave.ActionGraph], Any], simplify: bool
) -> None:
    path = FIXTURES / "public/v4/auto-apms/auto_apms_mission/config/orchestrator_base.xml"
    graph = beehave.analyze(path, simplify=simplify).graph
    first = {"BringUpError", "ResetEvent", "EmergencyEvent"}
    graph = replace(
        graph,
        vertices=tuple(
            replace(
                v, operator=beehave.Operator(phase="Startup" if v.label in first else "Handling")
            )
            if v.type is not None
            else v
            for v in graph.vertices
        ),
    )
    assert len(graph.edges) == (34 if simplify else 101)
    view = beehave.phase_view(graph)
    tab = show(graph)

    assert tab.locator(".link").count() == len(view.edges)
    # Arcs that read the same say which actions they leave from; the guard follows.
    guards = sorted(re.sub(r"^after [^:]*: ", "", words) for words in _arcs(tab))
    assert guards == _phase_edge_words(graph, "operator")
    assert "!(is_emergency == true) and prev_event_id != event_id" in guards
    assert "after BringUpError or ResetEvent or EmergencyEvent: …" in _arcs(tab)

    tab.evaluate("window.beehaveViewer.expandAll(true)")

    # One arc per pair of boxes and outcome, however many ways the document lists.
    assert tab.locator(".link").count() == 34
    tab.evaluate("window.beehaveViewer.setStatus({action: 'a1', status: 'running'})")
    assert "on failure → FAILURE" in tab.text_content("#bh-now")
