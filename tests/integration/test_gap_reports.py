"""The gap report on real, public trees, and on the three examples.

Low noise matters more than the number of rules: every finding on these trees
was read before it was pinned here. The text report of each public tree is a
snapshot, so a rule that starts to fire somewhere new shows up as a reviewable
diff. The totals are the ones recorded in docs/design/gap-report-results.md.

The reports are the default ones, on the graph with simplified guards. Each is
also made on the walk's graph: the findings must be the same, and only the
witness edges may differ.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

import beehave
from beehave.config import load_config
from tests.conftest import EXAMPLES
from tests.guards import assignments
from tests.integration.test_public_trees import NAV2_MODELS, PUBLIC, V3_TREES, V4_TREES
from tests.integration.test_py_trees_demos import DEMOS

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from syrupy.assertion import SnapshotAssertion

EXAMPLE_TREES = [
    ("aerial", "drone_mission"),
    ("mobile", "navigate_to_goal"),
    ("manipulation", "pick_and_place"),
]
EXAMPLE_FINDINGS = {
    "drone_mission": {"fall-through": 1, "masked-failure": 1, "unhandled-failure": 1},
    "navigate_to_goal": {"unhandled-failure": 1},
    "pick_and_place": {"unhandled-failure": 1},
}


class _TextSnapshot(SingleFileSnapshotExtension):
    _write_mode = WriteMode.TEXT
    file_extension = "txt"


@pytest.fixture
def in_public_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    # Relative paths keep snapshot locations independent of the checkout.
    monkeypatch.chdir(PUBLIC)


@pytest.fixture
def clean_blackboard() -> Iterator[None]:
    # Some py_trees factories register blackboard clients in a process-wide registry.
    py_trees = pytest.importorskip("py_trees")
    yield
    py_trees.blackboard.Blackboard.clear()


def _gaps(result: beehave.Analysis, config: beehave.Config | None = None) -> beehave.GapReport:
    """Lint the graph as a user gets it, and check the walk's graph says the same."""
    report = beehave.find_gaps(result.graph, result.tree, config=config)
    assert result.graph.simplified
    walked = replace(beehave.build_graph(result.tree), diagnostics=result.graph.diagnostics)
    raw = beehave.find_gaps(walked, result.tree, config=config)
    assert [_without_edges(f) for f in report.findings] == [_without_edges(f) for f in raw.findings]
    assert report.notes == raw.notes
    # A witness edge is one the user can see in the graph printed with the same flags.
    for shown in (report, raw):
        assert all(edge in shown.graph.edges for f in shown.findings for edge in f.edges)
    return report


def _without_edges(finding: beehave.Finding) -> tuple[object, ...]:
    return (finding.rule, finding.severity, finding.message, finding.path, finding.approximated_by)


def _models(relative: str) -> list[Path]:
    # Nav2 declares its conditions in a separate models file.
    return [NAV2_MODELS.relative_to(PUBLIC)] if relative.startswith("nav2/") else []


def _v3(relative: str) -> beehave.GapReport:
    return _gaps(beehave.analyze(relative, *_models(relative)))


def _by_rule(report: beehave.GapReport) -> dict[str, int]:
    return dict(Counter(f.rule.name for f in report.findings))


@pytest.mark.usefixtures("in_public_dir")
@pytest.mark.parametrize(("name", "relative"), V3_TREES, ids=[n for n, _ in V3_TREES])
def test_v3_tree_gaps(name: str, relative: str, snapshot: SnapshotAssertion) -> None:
    assert _v3(relative).to_text() == snapshot(extension_class=_TextSnapshot)


@pytest.mark.usefixtures("in_public_dir")
@pytest.mark.parametrize(("name", "files", "tree"), V4_TREES, ids=[n for n, _, _ in V4_TREES])
def test_v4_tree_gaps(
    name: str, files: tuple[str, ...], tree: str | None, snapshot: SnapshotAssertion
) -> None:
    report = _gaps(beehave.analyze(*files, tree=tree))

    assert report.to_text() == snapshot(extension_class=_TextSnapshot)


@pytest.mark.usefixtures("clean_blackboard")
@pytest.mark.parametrize(("name", "spec", "kwargs"), DEMOS, ids=[n for n, _, _ in DEMOS])
def test_py_trees_demo_gaps(
    name: str, spec: str, kwargs: dict[str, Any], snapshot: SnapshotAssertion
) -> None:
    report = _gaps(beehave.analyze_py_trees(beehave.load_py_trees(spec, **kwargs)))

    assert report.to_text() == snapshot(extension_class=_TextSnapshot)


@pytest.mark.usefixtures("in_public_dir")
def test_findings_on_the_public_btcpp_trees_by_rule() -> None:
    v3 = Counter[str]()
    for _, relative in V3_TREES:
        v3.update(_by_rule(_v3(relative)))
    v4 = Counter[str]()
    for _, files, tree in V4_TREES:
        v4.update(_by_rule(_gaps(beehave.analyze(*files, tree=tree))))

    assert dict(v3) == {
        "dead-branch": 1,
        "fall-through": 2,
        "unhandled-failure": 5,
        "unreachable-end": 1,
    }
    assert dict(v4) == {
        "dead-branch": 5,
        "fall-through": 2,
        "masked-failure": 23,
        "unhandled-failure": 29,
        "unreachable-action": 2,
    }


@pytest.mark.usefixtures("in_public_dir")
@pytest.mark.parametrize("simplify", [True, False], ids=["simplified", "raw"])
def test_no_guard_overlaps_another_and_a_hole_is_a_wait(simplify: bool) -> None:
    # Why there is no lint rule for it (ADR 0020): there is nothing to find.
    # Guards never overlap. A hole is not a gap of the tree either: an action
    # is not halted when no halted transition holds, and a tree that goes
    # round a loop without running an action waits (ADR 0021). A graph with
    # no halted transition, no region and no way back has no hole at all.
    graphs = [
        beehave.analyze(relative, *_models(relative), simplify=simplify).graph
        for _, relative in V3_TREES
    ]
    graphs += [
        beehave.analyze(*files, tree=tree, simplify=simplify).graph for _, files, tree in V4_TREES
    ]
    guarded = plain = 0
    for graph in graphs:
        order = {vertex.id: index for index, vertex in enumerate(graph.vertices)}
        ends = ("success", "failure", "skipped")
        waits = bool(graph.regions) or any(
            edge.outcome is beehave.Outcome.HALTED
            or (edge.target not in ends and order[edge.target] <= order[edge.source])
            for edge in graph.edges
        )
        plain += not waits
        leaving: dict[tuple[str, beehave.Outcome | None, int | None], list[beehave.Guard]] = (
            defaultdict(list)
        )
        for edge in graph.edges:
            leaving[edge.source, edge.outcome, edge.branch].append(edge.guard)
        for guards in leaving.values():
            guarded += any(guards)
            alternatives = [alt for guard in guards for alt in guard.alternatives]
            # No alternative asks for a check and its opposite.
            assert not any(lit.negate() in alt for alt in alternatives for lit in alt)
            atoms = list(dict.fromkeys(c for guard in guards for c in guard.conditions))
            for values in assignments(atoms):
                # Whatever the checks say, at most one edge is taken, and
                # exactly one where the tree cannot wait.
                taken = sum(guard.holds(values.__getitem__) for guard in guards)
                assert taken <= 1
                assert taken == 1 or waits

    assert guarded > 50
    assert plain > 10


@pytest.mark.usefixtures("clean_blackboard")
def test_findings_on_the_py_trees_demos_by_rule() -> None:
    demos = Counter[str]()
    for _, spec, kwargs in DEMOS:
        tree = beehave.load_py_trees(spec, **kwargs)
        demos.update(_by_rule(_gaps(beehave.analyze_py_trees(tree))))

    assert dict(demos) == {"dead-branch": 2, "fall-through": 1, "unhandled-failure": 6}


@pytest.mark.parametrize(("folder", "name"), EXAMPLE_TREES, ids=[n for _, n in EXAMPLE_TREES])
def test_example_findings_are_the_same_in_v3_and_v4(folder: str, name: str) -> None:
    v3 = _gaps(beehave.analyze(EXAMPLES / folder / f"{name}.xml"))
    v4 = _gaps(beehave.analyze(EXAMPLES / folder / f"{name}_v4.xml"))

    assert _by_rule(v3) == EXAMPLE_FINDINGS[name]
    assert [f.message for f in v4.findings] == [f.message for f in v3.findings]


@pytest.mark.usefixtures("clean_blackboard")
@pytest.mark.parametrize(("folder", "name"), EXAMPLE_TREES, ids=[n for _, n in EXAMPLE_TREES])
def test_example_findings_in_py_trees(folder: str, name: str) -> None:
    config = load_config(EXAMPLES / "beehave.yaml")
    root = beehave.load_py_trees(f"{EXAMPLES / folder / name}.py:create_root")

    report = _gaps(beehave.analyze_py_trees(root, config=config), config)

    # py_trees has no IfThenElse: the mobile example is a Selector, and a failed
    # docking falls through to navigation (see tests/unit/test_examples.py).
    expected = dict(EXAMPLE_FINDINGS[name])
    if name == "navigate_to_goal":
        expected["fall-through"] = 1
    if name == "drone_mission":
        # The examples' config lists LandNow under safety.actions: the same
        # gap is a safety-fall-through, an error.
        del expected["fall-through"]
        expected["safety-fall-through"] = 1
    assert _by_rule(report) == expected


def test_the_drone_example_reports_the_failed_landing_that_arms_again() -> None:
    report = _gaps(beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml"))

    finding = next(f for f in report.findings if f.rule.name == "fall-through")
    assert finding.message == (
        "when LandNow fails, Arm runs next, although it otherwise starts only when "
        "not IsBatteryCritical"
    )
    assert finding.path == "mission_with_failsafe/failsafe/LandNow"
    assert finding.location is not None
    assert finding.location.line == 14
    # The failsafe sits under reactive nodes, which the walk draws exactly:
    # the finding is asserted, not "under approximation".
    assert finding.approximated_by == ()
    assert not report.graph.diagnostics
