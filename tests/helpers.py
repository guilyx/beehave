"""What several test modules share: where things are, and a few checks.

A plain module: no fixture and no test lives here. The fixtures, the
Hypothesis profiles and ``--fail-on-skip`` are in ``tests/conftest.py``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import beehave
from beehave.model import Node, NodeKind
from beehave.render.labels import phase_arrows
from tests.guards import assignments

if TYPE_CHECKING:
    from beehave.graph import ActionGraph

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
EXAMPLES = ROOT / "examples"


def tree_xml(body: str, *, main: str | None = "Main", extra: str = "") -> str:
    """Wrap a single tree body in a BT.CPP v3 document."""
    main_attr = f' main_tree_to_execute="{main}"' if main else ""
    return f'<root{main_attr}><BehaviorTree ID="Main">{body}</BehaviorTree>{extra}</root>'


def edges(g: ActionGraph) -> list[str]:
    """The edges of a graph as the unit tests write them: ``A -success-> B [guard]``."""
    out = []
    for e in g.edges:
        src, dst = g.vertex(e.source).label, g.vertex(e.target).label
        arrow = f"-{e.outcome.value}->" if e.outcome else "->"
        guard = f" [{e.guard}]" if e.guard else ""
        out.append(f"{src} {arrow} {dst}{guard}")
    return out


def messages(g: ActionGraph) -> list[str]:
    """The message of every diagnostic of a graph."""
    return [d.message for d in g.diagnostics]


def act(name: str) -> Node:
    """A custom action node."""
    return Node(NodeKind.ACTION, name)


def outside_code_spans(line: str) -> str:
    """Return what CommonMark reads as text in ``line``: everything but its code spans.

    A backslash escape is read first, so an escaped backtick opens nothing.
    """
    out, position = [], 0
    token = re.compile(r"\\.|`+")
    while (opening := token.search(line, position)) is not None:
        closing = None
        if opening.group().startswith("`"):
            closing = re.compile(rf"(?<!`){opening.group()}(?!`)").search(line, opening.end())
        if closing is None:  # an escape, or a backtick string without its pair: literal
            out.append(line[position : opening.end()])
            position = opening.end()
            continue
        out.append(line[position : opening.start()])
        position = closing.end()
    return "".join(out) + line[position:]


def assert_inert(markdown: str) -> None:
    """Nothing a tree wrote is Markdown: no block starts, and markers only occur in code."""
    for line in markdown.splitlines():
        assert not line.startswith("#") or line.startswith("### "), line  # our own title
        text = outside_code_spans(line).replace("](https://guilyx.github.io/beehave/", "")
        text = re.sub(r"\\[\\`*_\[\]<&|~]", "", text)  # escaped: literal characters
        for marker in ("](", "@", "<", "://", "[", "`", "*", "&"):
            assert marker not in text.replace("**", "", 2).replace("[", "", 1), line


def assert_view_is_backed_by(view: beehave.PhaseView, graph: beehave.ActionGraph) -> None:
    # Every vertex is in exactly one box, and every box is drawn once.
    held = [a for p in view.phases for a in p.actions] + list(view.unphased)
    assert sorted(held) == sorted(v.id for v in graph.actions)
    # A region is inside one visit, with the ends of its branches, or a box of its own.
    inside = [r for p in view.phases for r in p.regions]
    assert sorted(inside + list(view.regions)) == sorted(r.id for r in graph.regions)
    for phase in view.phases:
        assert phase.actions, "a visit with no action"
        assert set(phase.actions) | set(phase.regions) <= set(phase.members)
        for region in phase.regions:
            assert {v.id for v in graph.members(region)} <= set(phase.members)
        assert {graph.vertex(m).kind.value for m in phase.members} <= {
            "action",
            "parallel",
            "branch_success",
            "branch_failure",
        }
    for region in view.regions:
        assert {region, f"{region}_success", f"{region}_failure"} <= set(view.boxes)
    members = [m for p in view.phases for m in p.members]
    assert len(set(members)) == len(members)
    assert len(set(view.boxes)) == len(view.boxes)
    assert set(view.boxes) == {view.box_of(v.id) for v in graph.vertices}
    # Every transition is inside a box or in exactly one phase edge.
    crossing = [
        i for i, e in enumerate(graph.edges) if view.box_of(e.source) != view.box_of(e.target)
    ]
    assert sorted(i for e in view.edges for i in e.transitions) == crossing
    assert len({(e.source, e.target, e.outcome, e.branch) for e in view.edges}) == len(view.edges)
    # No edge from a box to itself: a loop or a halt inside a visit stays inside.
    assert all(edge.source != edge.target for edge in view.edges)
    # A halted transition never makes one visit out of two.
    for transition in graph.edges:
        if transition.outcome is not beehave.Outcome.HALTED:
            source, target = view.box_of(transition.source), view.box_of(transition.target)
            names = {p.id: p.name for p in view.phases}
            if source != target and source in names and target in names:
                assert names[source] != names[target], transition
    # Every edge is drawn by exactly one arrow.
    arrows = phase_arrows(view, graph)
    assert sorted((s, a.target, a.outcome) for a in arrows for s in a.sources) == sorted(
        (e.source, e.target, e.outcome) for e in view.edges
    )
    assert all(len(a.sources) == 1 or a.outcome is beehave.Outcome.HALTED for a in arrows)
    for edge in view.edges:
        assert edge.transitions
        backing = [graph.edges[index] for index in edge.transitions]
        by_action: dict[str, list[beehave.Guard]] = {}
        for transition in backing:
            assert view.box_of(transition.source) == edge.source
            assert view.box_of(transition.target) == edge.target
            assert transition.outcome is edge.outcome
            assert transition.branch == edge.branch
            by_action.setdefault(transition.source, []).append(transition.guard)
        atoms = list(dict.fromkeys(c for t in backing for c in t.guard.conditions))
        assert set(edge.guard.conditions) <= set(atoms), "the edge names a check of its own"
        for values in assignments(atoms):
            says = edge.guard.holds(values.__getitem__)
            for guards in by_action.values():
                goes = any(guard.holds(values.__getitem__) for guard in guards)
                # Never a condition that does not hold on a transition it stands for.
                assert says or not goes, f"{edge}: {values}"
                # Exact: each action goes this way exactly when the guard holds.
                assert goes or not says or not edge.exact, f"{edge}: {values}"
