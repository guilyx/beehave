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
from typing import TYPE_CHECKING, Any

import pytest

import beehave
from beehave.config import load_config
from tests.conftest import EXAMPLES

if TYPE_CHECKING:
    from collections.abc import Iterator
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


@pytest.fixture
def page(browser: Any, drone_page: Path) -> Iterator[Any]:
    tab = browser.new_page()
    problems: list[str] = []
    tab.on("pageerror", lambda error: problems.append(f"error: {error}"))
    tab.on("console", lambda m: problems.append(f"{m.type}: {m.text}") if m.type == "error" else 0)
    tab.on("request", lambda r: None if r.url.startswith("file:") else problems.append(r.url))
    tab.goto(drone_page.as_uri())
    yield tab
    assert problems == []
    tab.close()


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
