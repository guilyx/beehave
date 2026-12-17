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
from tests.unit.test_schema import HARD_TREES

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
    # 21 edges of the phase view: 16 arcs, and the five phases the failsafe
    # can stop share one rail.
    assert page.locator(".link").count() == 17
    assert page.locator(".link.rail").count() == 1
    assert page.locator(".link.rail .stub").count() == 5
    assert page.locator(".link.rail .guard").all_text_contents() == [
        "interrupted because battery critical"
    ]
    assert page.get_attribute(".link.rail", "data-from") == "p1 p2 p3 p4 p6"
    assert page.get_attribute(".link.rail", "data-to") == "p5"
    assert "Not started" in page.text_content("#bh-now")
    assert page.evaluate("window.beehaveViewer.graphHash").startswith("sha256:")


def test_a_running_action_is_highlighted_with_what_comes_next(page: Any) -> None:
    accepted = page.evaluate("window.beehaveViewer.setStatus({action: 'a4', status: 'running'})")

    assert accepted is True
    # Its phase opened, the action is marked, and both ways out are emphasised.
    assert "is-running" in _classes(page, "a4")
    assert page.locator(".frame.has-running").count() == 1
    # Success, the retry (an arc back to itself), and failure once the attempts ran out.
    assert page.locator('.link.hot[data-from="a4"]').count() == 3
    assert page.locator('.link.hot.loop[data-from="a4"] .edge.failure.loop').count() == 1
    assert page.locator('.link.loop[data-from="a4"] .guard').all_text_contents() == [
        "↻ fewer than 3 attempts failed"
    ]
    # Its halted transition is on the rail of the failsafe, which is emphasised too.
    assert page.locator(".link.rail.hot").count() == 1
    now = page.text_content("#bh-now")
    assert "Flying to survey_point · Transit" in now
    assert "on success → Taking a picture · Search" in now
    assert "on failure, while fewer than 3 attempts failed → again" in now
    assert "on failure, if 3 attempts failed → Flying home · Return" in now
    assert "if interrupted because battery critical → Emergency landing · Land#1" in now
    page.evaluate("window.beehaveViewer.setLabels('node')")
    assert "if halted because IsBatteryCritical → LandNow · Land#1" in page.text_content("#bh-now")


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
    assert len(graph.edges) == (32 if simplify else 37)
    view = beehave.phase_view(graph)
    tab = show(graph)

    # The tree is a Parallel whose branches are in two phases: the region is a
    # box of its own, with the ends of its branches.
    assert view.regions == ("r1",)
    assert tab.locator(".link").count() == len(view.edges)
    assert tab.locator(".row.parallel.unphased").count() == 1
    assert tab.locator(".row.branch_success").count() == 1
    words = [re.sub(r"^branch \d+ if ", "", text) for text in _arcs(tab)]
    assert sorted(w for w in words if not w.startswith("branch")) == sorted(
        _phase_edge_words(graph, "operator")
    )
    assert "branch 1 if !(is_emergency == true) and prev_event_id != event_id" in _arcs(tab)

    tab.evaluate("window.beehaveViewer.expandAll(true)")

    # One arc per pair of boxes, outcome and branch, however many ways the document lists.
    steps = {(e.source, e.target, e.outcome, e.branch) for e in graph.edges}
    assert tab.locator(".link").count() == len(steps) == 32
    # The first branch goes round: two actions that start each other again.
    assert tab.locator(".link.loop").count() == 6
    tab.evaluate("window.beehaveViewer.setStatus({action: 'a1', status: 'running'})")
    assert "on failure → FAILURE" in tab.text_content("#bh-now")


# ------------------------------- loops, halted transitions and regions ---

HARD = beehave.Ontology(
    actions={
        "Fly": beehave.OntologyEntry(label="Flying", phase="Transit"),
        "Scan": beehave.OntologyEntry(label="Scanning", phase="Search"),
        "Track": beehave.OntologyEntry(label="Tracking", phase="Search"),
        "Land": beehave.OntologyEntry(label="Landing", phase="Land"),
        "Parallel": beehave.OntologyEntry(label="Searching"),
    },
    conditions={"C": beehave.OntologyEntry(label="door open", negated="door closed")},
)


def _hard(body: str, ontology: beehave.Ontology = HARD) -> beehave.ActionGraph:
    xml = f'<root main_tree_to_execute="Main"><BehaviorTree ID="Main">{body}</BehaviorTree>'
    flat = beehave.flatten(beehave.parse_string(f"{xml}{CHECKS}</root>"))
    return beehave.apply_ontology(
        beehave.simplify_guards(beehave.build_graph(flat)), flat, ontology
    )


def _status(tab: Any, *steps: str) -> list[bool]:
    return [
        tab.evaluate(
            "(e) => window.beehaveViewer.setStatus(e)",
            {"action": step.split()[0], "status": step.split()[1]},
        )
        for step in steps
    ]


def test_the_api_of_the_page_did_not_change(page: Any) -> None:
    api = page.evaluate("Object.keys(window.beehaveViewer).sort()")

    assert api == [
        "expandAll", "graphHash", "receive", "reset", "setLabels", "setStatus", "setTerminal",
        "version",
    ]  # fmt: skip
    assert page.evaluate("window.beehaveViewer.version") == 1


def test_a_halt_follows_the_halted_transition(page: Any) -> None:
    # Flying to the survey point is stopped while it runs (running, then idle),
    # and the emergency landing starts.
    assert _status(page, "a2 running", "a2 success", "a3 running", "a3 success", "a4 running") == (
        [True] * 5
    )
    assert _status(page, "a4 idle", "a1 running") == [True, True]
    page.evaluate("window.beehaveViewer.expandAll(false)")

    assert "has-running" in _classes(page, "p5")
    assert page.locator(".link.rail.taken").count() == 1
    # Only the stub of the phase that was halted is marked.
    assert page.locator(".link.rail .stub.taken").count() == 1
    assert page.get_attribute(".link.rail .stub.taken", "data-from") == "p2"
    page.evaluate("window.beehaveViewer.expandAll(true)")
    assert page.get_attribute(".link.rail .stub.taken", "data-from") == "a4"
    # An action that goes idle after it finished was reset, not halted.
    page.evaluate("window.beehaveViewer.reset()")
    _status(page, "a2 running", "a2 success", "a2 idle", "a3 running")
    assert page.locator(".link.rail.taken").count() == 0
    assert page.locator('.link.taken[data-from="a2"] .edge.success').count() == 1


def test_a_retry_follows_the_arc_back(page: Any) -> None:
    _status(page, "a4 running", "a4 failure", "a4 running")

    assert page.locator('.link.loop.taken[data-from="a4"]').count() == 1
    assert "on failure, while fewer than 3 attempts failed → again (taken)" in (
        page.text_content("#bh-now")
    )
    page.evaluate("window.beehaveViewer.expandAll(false)")
    # Inside a closed phase the retry is not an arc: the box has none to itself.
    assert page.locator(".link.loop").count() == 0


def test_a_loop_across_phases_is_an_arc_back(show: Callable[[beehave.ActionGraph], Any]) -> None:
    tab = show(_hard('<Repeat num_cycles="3"><Sequence><Fly/><Scan/></Sequence></Repeat>'))

    assert tab.locator(".link.loop").count() == 1
    assert tab.locator(".link.loop .edge.success.loop").count() == 1
    assert tab.locator(".link.loop .guard").all_text_contents() == ["↻ fewer than 3 cycles done"]
    tab.click('.row[data-id="p2"]')
    tab.click('.row[data-id="a2"]')
    now = tab.text_content("#bh-now")
    assert "on success, while fewer than 3 cycles done → back to Flying · Transit" in now
    assert "on success, if 3 cycles done → SUCCESS" in now


def test_one_halted_transition_is_a_thick_arc_with_its_reason(
    show: Callable[[beehave.ActionGraph], Any],
) -> None:
    tab = show(_hard("<Sequence><Fly/><ReactiveSequence><C/><Scan/></ReactiveSequence></Sequence>"))

    assert tab.locator(".link.rail").count() == 0
    assert tab.locator(".link .edge.halted").count() == 1
    assert "interrupted because door closed" in _arcs(tab)
    tab.evaluate("window.beehaveViewer.setLabels('node')")
    assert "halted because not C" in _arcs(tab)
    _status(tab, "a2 running")
    assert "if halted because not C → FAILURE" in tab.text_content("#bh-now")


REGION = (
    "<Sequence><Fly/>"
    '<Parallel name="both" success_threshold="2" failure_threshold="1">'
    "<Scan/><Sequence><C/><Track/></Sequence>"
    "</Parallel><Land/></Sequence>"
)


def test_a_region_inside_a_phase_is_a_group(show: Callable[[beehave.ActionGraph], Any]) -> None:
    graph = _hard(REGION)
    assert beehave.phase_view(graph).phase("p2").regions == ("r1",)
    tab = show(graph)

    # Closed, the phase is one box; nothing of the region shows.
    assert tab.locator(".row").count() == 6
    assert tab.locator("#bh-svg .region").count() == 0
    tab.click('.row[data-id="p2"]')
    # Open: the region, its two actions and the two ends of its branches, in a frame.
    assert tab.locator("#bh-svg .region").count() == 1
    assert tab.get_attribute("#bh-svg .region", "data-region") == "r1"
    assert tab.locator(".row.parallel").count() == 1
    assert tab.locator(".row.branch_success, .row.branch_failure").count() == 2
    assert tab.text_content('.row[data-id="r1"] .name') == "∥ Searching"
    frame = tab.locator("#bh-svg .region").bounding_box()
    for vertex in ("r1", "a2", "a3", "r1_success", "r1_failure"):
        box = tab.locator(f'.row[data-id="{vertex}"] .shape').bounding_box()
        assert frame["y"] <= box["y"]
        assert box["y"] + box["height"] <= frame["y"] + frame["height"]
    assert "branch 1" in _arcs(tab)
    assert "branch 2 if door open" in _arcs(tab)

    tab.click('.row[data-id="r1"]')
    now = tab.text_content("#bh-now")
    assert "succeeds when all 2 branches succeed" in now
    assert "starts branch 1 → Scanning · Search" in now
    assert "starts branch 2, if door open → Tracking · Search" in now
    assert "starts branch 2, if door closed → Searching: branch failed · Search" in now
    assert "on success → Landing · Land" in now
    tab.click('.row[data-id="a2"]')
    assert "on success → Searching: branch succeeded" in tab.text_content("#bh-now")


def test_a_run_through_a_region_marks_the_way_in_and_the_way_out(
    show: Callable[[beehave.ActionGraph], Any],
) -> None:
    tab = show(_hard(REGION))

    # A region is not an action: it has no status of its own.
    assert _status(tab, "r1 running") == [False]
    assert _status(tab, "a1 running", "a1 success", "a2 running", "a3 running") == [True] * 4
    tab.evaluate("window.beehaveViewer.expandAll(true)")
    assert tab.locator(".row.is-running").count() == 2
    # Fly → the region, and the starts of the two branches that run.
    assert tab.locator('.link.taken[data-from="a1"]').count() == 1
    assert tab.locator('.link.taken[data-from="r1"] .edge.branch').count() == 2

    _status(tab, "a2 success", "a3 success", "a4 running")
    tab.evaluate("window.beehaveViewer.expandAll(true)")
    # The last branch succeeded, and the region has one transition to Land.
    assert tab.locator('.link.taken[data-from="a3"] .edge.success').count() == 1
    assert tab.locator('.link.taken[data-from="r1"] .edge.success').count() == 1


def test_a_region_over_two_phases_is_a_box_of_its_own(
    show: Callable[[beehave.ActionGraph], Any],
) -> None:
    ontology = replace(
        HARD,
        actions={**HARD.actions, "Track": beehave.OntologyEntry(label="Tracking", phase="Land")},
    )
    graph = _hard(REGION, ontology)
    assert beehave.phase_view(graph).regions == ("r1",)
    tab = show(graph)

    assert tab.locator(".row.parallel.unphased").count() == 1
    assert tab.text_content('.row[data-id="r1_success"] .name') == "Searching: branch succeeded"
    assert "branch 1" in _arcs(tab)
    tab.evaluate("window.beehaveViewer.expandAll(true)")
    assert tab.locator("#bh-svg .region").count() == 0
    assert _status(tab, "a2 running", "a3 running") == [True, True]
    tab.evaluate("window.beehaveViewer.expandAll(true)")
    assert tab.locator(".row.is-running").count() == 2


def test_pages_of_generated_hard_trees_draw_without_an_error(
    show: Callable[[beehave.ActionGraph], Any],
) -> None:
    phases = {
        "TakeOff": "Takeoff",
        "Scan": "Search",
        "Track": "Land",
        "Land": "Land",
        "LandNow": "Land",
    }
    ontology = beehave.Ontology(
        actions={name: beehave.OntologyEntry(phase=phase) for name, phase in phases.items()}
    )
    for tree in HARD_TREES.values():
        body = tree.replace("BatteryCritical", "C").replace("Ready", "E").replace("Seen", "G")
        graph = _hard(body, ontology)
        tab = show(graph)
        view = beehave.phase_view(graph)
        assert tab.locator(".row").count() == len(view.boxes)
        tab.evaluate("window.beehaveViewer.expandAll(true)")
        shown = sum(
            v.kind.value not in ("start", "success", "failure") for v in graph.vertices
        ) + len(view.phases)
        assert tab.locator(".row").count() == shown + 3
        for vertex in graph.actions:
            assert _status(tab, f"{vertex.id} running", f"{vertex.id} idle") == [True, True]


# ------------------------------------------------ labels keep off the rail ---

_GEOMETRY = """() => {
  const box = (e) => { const b = e.getBBox(); return [b.x, b.y, b.x + b.width, b.y + b.height]; };
  const numbers = (e) => e.getAttribute('d').match(/-?[0-9.]+/g).map(Number);
  const strokes = [];
  document.querySelectorAll('.link.rail').forEach((rail) => {
    rail.querySelectorAll('path.stub').forEach((stub) => {
      const [x1, y, x2] = numbers(stub);  // M x1 y H x2
      strokes.push([Math.min(x1, x2), y, Math.max(x1, x2), y]);
    });
    const [x, top, bottom, , at, to] = numbers(rail.querySelector('path.edge:not(.stub)'));
    strokes.push([x, top, x, bottom]);  // M x top V bottom
    strokes.push([Math.min(x, to), at, Math.max(x, to), at]);  // M x at H to
  });
  const labels = [...document.querySelectorAll('.link .guard')].map(
    (e) => [e.textContent, box(e)]);
  return {labels: labels, strokes: strokes};
}"""


def _overlaps(a: list[float], b: list[float], margin: float = 0.0) -> bool:
    return (
        a[0] < b[2] + margin
        and b[0] < a[2] + margin
        and a[1] < b[3] + margin
        and b[1] < a[3] + margin
    )


def _crowded(tab: Any) -> list[str]:
    """The labels of the page that sit on a rail of halted transitions, or on each other."""
    geometry = tab.evaluate(_GEOMETRY)
    labels = geometry["labels"]
    # A halted stroke is up to 4.5 wide: half of it, and a little air.
    on_rail = [
        f"'{text}' is on a rail"
        for text, box in labels
        if any(_overlaps(box, stroke, margin=3) for stroke in geometry["strokes"])
    ]
    on_each_other = [
        f"'{text}' is on '{other}'"
        for index, (text, box) in enumerate(labels)
        for other, other_box in labels[index + 1 :]
        if _overlaps(box, other_box)
    ]
    assert labels
    assert geometry["strokes"]
    return on_rail + on_each_other


def test_no_label_sits_on_the_rail_of_the_failsafe_or_on_another_label(page: Any) -> None:
    # The view of the report: Transit open, flying to the waypoint. The dimmed
    # labels of the other arcs ("battery critical", "interrupted because
    # battery not critical", "battery too low for the survey") were drawn
    # across the rail that every phase is halted along.
    _status(page, "a4 running")
    assert page.locator(".link.rail .stub").count() == 5

    assert _crowded(page) == []


@pytest.mark.parametrize("labels", ["operator", "node"])
@pytest.mark.parametrize("opened", [False, True], ids=["closed", "open"])
def test_labels_keep_off_the_rail_with_every_phase_open_or_closed(
    page: Any, labels: str, opened: bool
) -> None:
    page.evaluate("(labels) => window.beehaveViewer.setLabels(labels)", labels)
    page.evaluate("(opened) => window.beehaveViewer.expandAll(opened)", opened)

    assert _crowded(page) == []
    # The page is as wide as what it draws: no label is cut at the edge.
    width = page.evaluate("document.getElementById('bh-svg').viewBox.baseVal.width")
    assert all(box[2] <= width for _, box in page.evaluate(_GEOMETRY)["labels"])


# ------------------------------------------------- who may send events ---

GCS = "https://gcs.example"
VIEWER = "https://viewer.example"
READY = (
    "<script>window.ready = null;"
    'addEventListener("message", (m) => { if (m.data.beehave === "ready") ready = m; });'
    "</script>"
)
FRAME = (
    f'<!DOCTYPE html><iframe id="view" src="{VIEWER}/view.html" width="900" height="700"></iframe>'
)
# A page of the allowed origin that is not the parent of the viewer: its sibling.
SIBLING = (
    "<!DOCTYPE html><script>addEventListener('message', (m) => "
    "parent.frames[0].postMessage(m.data, '*'));</script>"
)


@pytest.fixture
def served(browser: Any, drone_page: Path) -> Iterator[Callable[[str, str | None], Any]]:
    """Open a host page at an origin, with the viewer in an iframe at another one.

    Nothing leaves the machine: every request is answered from here.
    """
    config = load_config(EXAMPLES / "beehave.yaml")
    graph = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml", config=config).graph
    contexts: list[Any] = []
    problems: list[str] = []

    def open_host(origin: str, allowed: str | None) -> Any:
        pages = {
            f"{VIEWER}/view.html": beehave.to_html(graph, allowed_origin=allowed),
            f"{origin}/host.html": FRAME + READY,
            f"{origin}/two.html": FRAME
            + f'<iframe id="sibling" src="{GCS}/sibling.html"></iframe>',
            f"{GCS}/sibling.html": SIBLING,
        }
        context = browser.new_context()
        contexts.append(context)

        def answer(route: Any) -> None:
            body = pages.get(route.request.url)
            if body is None:
                problems.append(route.request.url)
                route.abort()
            else:
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

        context.route("**/*", answer)
        tab = context.new_page()
        tab.on("pageerror", lambda error: problems.append(f"error: {error}"))
        return tab

    yield open_host
    assert problems == []
    for context in contexts:
        context.close()


def _settled(frame: Any) -> None:
    """Wait until the viewer handled what was posted to it and drew it."""
    frame.evaluate(
        "() => new Promise((done) => setTimeout(() => requestAnimationFrame(() => "
        "requestAnimationFrame(done)), 20))"
    )


def _viewer(tab: Any) -> Any:
    tab.wait_for_function("document.getElementById('view').contentWindow.length === 0")
    frame = next(frame for frame in tab.frames if frame.url.startswith(VIEWER))
    frame.wait_for_function("window.beehaveViewer !== undefined")
    return frame


def test_the_allowed_origin_drives_the_page_and_is_told_it_is_ready(
    served: Callable[[str, str | None], Any],
) -> None:
    tab = served(GCS, GCS)
    tab.goto(f"{GCS}/host.html")
    tab.wait_for_function("window.ready !== null")
    frame = _viewer(tab)

    assert tab.evaluate("window.ready.origin") == VIEWER
    assert tab.evaluate("window.ready.data.graph_hash").startswith("sha256:")
    _post(tab, _events("a2 running", "a2 success", "a3 running"))

    frame.locator('.row.is-running[data-id="a3"]').wait_for()


def test_another_origin_is_not_told_and_cannot_drive_the_page(
    served: Callable[[str, str | None], Any],
) -> None:
    tab = served("https://evil.example", GCS)
    tab.goto("https://evil.example/host.html")
    frame = _viewer(tab)

    _post(tab, _events("a2 running", "a2 success", "a3 running"))
    _post(tab, {"graph_hash": "sha256:forged-banner-text"})
    _post(tab, {"terminal": "SUCCESS"})
    _settled(frame)

    assert frame.locator(".row.is-running").count() == 0
    assert frame.locator(".row.reached").count() == 0
    assert frame.locator("#bh-stale").is_hidden()
    assert tab.evaluate("window.ready") is None  # "ready" went to the allowed origin only
    # The page's own API still works: it is the embedding page's code that calls it.
    assert frame.evaluate("window.beehaveViewer.setStatus({action: 'a2', status: 'running'})")


def test_a_window_of_the_allowed_origin_that_is_not_the_parent_cannot_drive_the_page(
    served: Callable[[str, str | None], Any],
) -> None:
    tab = served("https://evil.example", GCS)
    tab.goto("https://evil.example/two.html")
    frame = _viewer(tab)
    sibling = (
        "(message) => document.getElementById('sibling').contentWindow.postMessage(message, '*')"
    )

    tab.evaluate(sibling, _events("a2 running"))
    _settled(frame)

    assert frame.locator(".row.is-running").count() == 0


def test_without_an_allowed_origin_any_window_can_drive_the_page(
    served: Callable[[str, str | None], Any],
) -> None:
    tab = served("https://evil.example", None)
    tab.goto("https://evil.example/host.html")
    tab.wait_for_function("window.ready !== null")
    frame = _viewer(tab)

    _post(tab, _events("a2 running"))

    frame.locator('.row.is-running[data-id="a2"]').wait_for()


COUNT_DRAWS = """() => {
    window.draws = 0;
    const get = document.getElementById.bind(document);
    document.getElementById = (id) => {
        if (id === "bh-stale") window.draws += 1;  // every drawing looks it up once
        return get(id);
    };
}"""


def test_a_text_of_many_events_is_drawn_once(page: Any) -> None:
    page.evaluate(COUNT_DRAWS)
    steps = ["a2 running", "a2 success"] * 200

    assert _receive(page, _events(*steps, "a3 running")) is True

    assert page.evaluate("window.draws") == 1
    assert _classes(page, "a3").count("is-running") == 1


def test_a_flood_of_messages_is_drawn_once_per_frame(
    served: Callable[[str, str | None], Any],
) -> None:
    tab = served(GCS, GCS)
    tab.goto(f"{GCS}/host.html")
    tab.wait_for_function("window.ready !== null")
    frame = _viewer(tab)
    frame.evaluate(COUNT_DRAWS)

    tab.evaluate(
        "(lines) => { const view = document.getElementById('view').contentWindow;"
        " for (const line of lines) view.postMessage(line, '*'); }",
        [*_events(*["a2 running", "a2 success"] * 250).split("\n"), _events("a3 running")],
    )
    frame.locator('.row.is-running[data-id="a3"]').wait_for()

    assert frame.evaluate("window.draws") <= 5  # 501 before
