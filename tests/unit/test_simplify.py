"""Simplify: one edge between two vertices, with the shortest honest guard.

Edges are written ``source -outcome-> target [guard]``, as in test_walk.py.
"""

from __future__ import annotations

from beehave.config import config_from_dict
from beehave.diagnostics import Severity
from beehave.flatten import flatten
from beehave.graph import (
    START,
    SUCCESS,
    ActionGraph,
    Condition,
    Edge,
    Guard,
    Literal,
    Vertex,
    VertexKind,
)
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.simplify import DEFAULT_MAX_GUARD_ATOMS, any_of, check_order, simplify_guards
from beehave.walk import build_graph

CONFIG = config_from_dict(
    {
        "conditions": ["C", "D", "E", *(f"C{n}" for n in range(20))],
        "bookkeeping": {"Log": {}, "Note": {"never_fails": True}},
    }
)


def raw(body: str, *, v4: bool = False) -> ActionGraph:
    marker = ' BTCPP_format="4"' if v4 else ""
    xml = f'<root{marker}><BehaviorTree ID="T">{body}</BehaviorTree></root>'
    document = (parse_v4 if v4 else parse_string)(xml, config=CONFIG)
    return build_graph(flatten(document))


def simplified(body: str, *, v4: bool = False, max_atoms: int = 16) -> ActionGraph:
    return simplify_guards(raw(body, v4=v4), max_atoms=max_atoms)


def edges(g: ActionGraph) -> list[str]:
    out = []
    for e in g.edges:
        src, dst = g.vertex(e.source).label, g.vertex(e.target).label
        arrow = f"-{e.outcome.value}->" if e.outcome else "->"
        guard = f" [{e.guard}]" if e.guard else ""
        out.append(f"{src} {arrow} {dst}{guard}")
    return out


# ----------------------------------------------------------------- merging ---


def test_edges_between_the_same_vertices_become_one_with_an_or() -> None:
    body = "<Sequence><Fallback><C/><D/></Fallback><A/></Sequence>"

    assert edges(raw(body))[:3] == [
        "START -> A [C]",
        "START -> A [not C and D]",
        "START -> FAILURE [not C and not D]",
    ]
    assert edges(simplified(body))[:2] == [
        "START -> A [C or D]",
        "START -> FAILURE [not C and not D]",
    ]


def test_edges_with_different_outcomes_or_targets_are_not_merged() -> None:
    g = simplified("<Fallback><Sequence><A/><C/></Sequence><B/></Fallback>")

    assert edges(g) == [
        "START -> A",
        "A -success-> SUCCESS [C]",
        "A -success-> B [not C]",
        "A -failure-> B",
        "B -success-> SUCCESS",
        "B -failure-> FAILURE",
    ]


def test_a_graph_without_guards_is_unchanged_but_marked() -> None:
    g = raw("<Sequence><A/><B/></Sequence>")

    result = simplify_guards(g)

    assert (result.vertices, result.edges, result.diagnostics) == (
        g.vertices,
        g.edges,
        g.diagnostics,
    )
    assert (g.simplified, result.simplified) == (False, True)


# ------------------------------------------------------------ simplifying ---


def test_a_check_that_decides_nothing_is_dropped() -> None:
    # "C and D, or C and not D" is "C".
    body = "<Sequence><C/><ForceSuccess><D/></ForceSuccess><A/></Sequence>"

    assert edges(raw(body))[:2] == ["START -> A [C and D]", "START -> A [C and not D]"]
    assert edges(simplified(body))[:2] == ["START -> A [C]", "START -> FAILURE [not C]"]


def test_a_guard_that_always_holds_is_dropped() -> None:
    body = "<Sequence><ForceSuccess><C/></ForceSuccess><A/></Sequence>"

    assert edges(raw(body))[:2] == ["START -> A [C]", "START -> A [not C]"]
    g = simplified(body)
    assert edges(g)[0] == "START -> A"
    assert g.edges[0].guard == Guard()


def test_a_wider_way_absorbs_a_narrower_one() -> None:
    # "C; or else D and E; or else D and not E" is "C or D".
    body = (
        "<Sequence><Fallback><C/><Sequence><D/><ForceSuccess><E/></ForceSuccess></Sequence>"
        "</Fallback><A/></Sequence>"
    )

    assert edges(simplified(body))[:2] == [
        "START -> A [C or D]",
        "START -> FAILURE [not C and not D]",
    ]


def test_a_long_chain_of_checks_reads_as_one_or() -> None:
    checks = "".join(f"<C{n}/>" for n in range(12))

    g = simplified(f"<Sequence><Fallback>{checks}</Fallback><A/></Sequence>")

    assert edges(g)[0] == "START -> A [" + " or ".join(f"C{n}" for n in range(12)) + "]"
    assert not g.diagnostics


def test_checks_are_written_in_the_order_the_tree_makes_them() -> None:
    # The walk meets E (on the way through C) before it meets D.
    body = "<Sequence><Fallback><C/><D/></Fallback><E/><A/></Sequence>"

    assert [e for e in edges(raw(body)) if e.startswith("START -> A")] == [
        "START -> A [C and E]",
        "START -> A [not C and D and E]",
    ]
    assert edges(simplified(body))[:2] == [
        "START -> A [(C and E) or (D and E)]",
        "START -> FAILURE [(not C and not D) or not E]",
    ]


def test_literals_keep_the_node_of_the_first_check() -> None:
    g = simplified("<Sequence><Fallback><C/><D/></Fallback><A/></Sequence>")

    assert [c.node.path for c in g.edges[0].guard.conditions if c.node] == [
        "Sequence/Fallback/C",
        "Sequence/Fallback/D",
    ]


def test_skips_simplify_like_any_other_check() -> None:
    body = '<Sequence><A _skipIf="paused"/><B/></Sequence>'

    assert edges(raw(body, v4=True))[:2] == ["START -> B [paused]", "START -> A [!paused]"]
    g = simplified('<Sequence><ForceSuccess _skipIf="paused"><C/></ForceSuccess><A/></Sequence>')
    assert edges(g)[0] == "START -> A"


# ------------------------------------------------ what is not the same check ---


def test_a_script_and_its_negation_are_two_checks() -> None:
    # Beehave does not read scripts: "ready" and "!ready" are unrelated to it.
    body = (
        '<Sequence><Fallback><ScriptCondition code="ready"/><ScriptCondition code="!ready"/>'
        "</Fallback><A/></Sequence>"
    )

    assert edges(simplified(body, v4=True))[:2] == [
        "START -> A [ready or !ready]",
        "START -> FAILURE [!ready and ready]",
    ]


def test_two_nodes_watching_one_entry_are_two_checks() -> None:
    body = (
        '<Sequence><Fallback><WasEntryUpdated entry="{goal}"/>'
        '<Inverter><WasEntryUpdated entry="{goal}"/></Inverter></Fallback><A/></Sequence>'
    )

    g = simplified(body, v4=True)

    assert edges(g)[:2] == [
        "START -> A [goal updated or not goal updated]",
        "START -> FAILURE [not goal updated and goal updated]",
    ]
    assert len({c.key for c in g.edges[0].guard.conditions}) == 2


def test_two_bookkeeping_results_are_two_checks() -> None:
    body = "<Sequence><A/><Fallback><Log/><Inverter><Log/></Inverter></Fallback><B/></Sequence>"

    assert edges(simplified(body))[1:3] == [
        "A -success-> B [Log succeeded or Log failed]",
        "A -success-> FAILURE [Log failed and Log succeeded]",
    ]


def test_a_check_repeated_after_a_write_is_another_check() -> None:
    # Note may write what C reads: "C, then not C" is a real way through.
    body = "<Sequence><C/><Note/><Inverter><C/></Inverter><A/></Sequence>"

    g = simplified(body)

    assert edges(g)[:2] == ["START -> FAILURE [not C or C]", "START -> A [C and not C]"]
    assert [(lit.condition.epoch, lit.positive) for lit in g.edges[1].guard.literals] == [
        (0, True),
        (1, False),
    ]


def test_checks_before_and_after_a_write_do_not_cancel() -> None:
    # (C) or (not C, write, C): the two C are not the same check, so this is
    # "C before or C after", never "always".
    body = "<Sequence><Fallback><C/><Sequence><Note/><C/></Sequence></Fallback><A/></Sequence>"

    g = simplified(body)

    assert edges(g)[:2] == ["START -> A [C or C]", "START -> FAILURE [not C]"]
    assert len(g.edges[1].guard.literals) == 2
    assert [c.epoch for c in g.edges[0].guard.conditions] == [0, 1]


def test_only_the_check_that_decides_is_kept_across_a_write() -> None:
    before = "<Sequence><C/><Note/><ForceSuccess><C/></ForceSuccess><A/></Sequence>"
    after = "<Sequence><ForceSuccess><C/></ForceSuccess><Note/><C/><A/></Sequence>"

    assert [c.epoch for c in simplified(before).edges[0].guard.conditions] == [0]
    assert [c.epoch for c in simplified(after).edges[0].guard.conditions] == [1]
    assert edges(simplified(before))[0] == edges(simplified(after))[0] == "START -> A [C]"


def test_a_check_repeated_after_a_write_is_shown_once_per_alternative() -> None:
    g = simplified("<Sequence><C/><Note/><C/><A/></Sequence>")

    assert edges(g)[0] == "START -> A [C]"
    assert [c.epoch for c in g.edges[0].guard.conditions] == [0, 1]


def test_a_write_in_a_script_starts_a_new_epoch_too() -> None:
    body = (
        '<Sequence><ScriptCondition code="x &gt; 0"/><Script code="x := 0"/>'
        '<ScriptCondition code="x &gt; 0"/><A/></Sequence>'
    )

    g = simplified(body, v4=True)

    assert [(str(lit), lit.condition.epoch) for lit in g.edges[0].guard.literals] == [
        ("x > 0", 0),
        ("x > 0", 1),
    ]


# -------------------------------------------------------------------- cap ---


def test_a_guard_over_the_cap_is_left_as_the_walk_found_it() -> None:
    checks = "".join(f"<C{n}/>" for n in range(4))
    body = f"<Sequence><Fallback>{checks}</Fallback><A/></Sequence>"

    g = simplified(body, max_atoms=3)

    assert edges(g)[:5] == edges(raw(body))[:5]
    assert [(d.code, d.severity, d.message) for d in g.diagnostics] == [
        (
            "guard-not-simplified",
            Severity.INFO,
            (
                "the 4 transitions from 'START' to 'A' check 4 conditions, more than 3; "
                "their guards are not simplified"
            ),
        )
    ]
    assert g.simplified


def test_the_cap_counts_checks_not_ways() -> None:
    checks = "".join(f"<C{n}/>" for n in range(4))

    g = simplified(f"<Sequence><Fallback>{checks}</Fallback><A/></Sequence>", max_atoms=4)

    assert edges(g)[0] == "START -> A [C0 or C1 or C2 or C3]"
    assert not g.diagnostics


def test_one_long_conjunction_is_never_over_the_cap() -> None:
    checks = "".join(f"<C{n}/>" for n in range(18))

    g = simplified(f"<Sequence>{checks}<A/></Sequence>")

    assert edges(g)[0] == "START -> A [" + " and ".join(f"C{n}" for n in range(18)) + "]"
    # The 18 ways to FAILURE are over the default cap.
    assert DEFAULT_MAX_GUARD_ATOMS == 16
    assert [d.code for d in g.diagnostics] == ["guard-not-simplified"]
    assert len([e for e in g.edges if e.source == START]) == 19


# --------------------------------------------------------- hand-made graphs ---


def _graph(*edges: Edge) -> ActionGraph:
    vertices = (
        Vertex(START, VertexKind.START, "START"),
        Vertex(SUCCESS, VertexKind.SUCCESS, "SUCCESS"),
    )
    return ActionGraph("T", "test", vertices, edges)


def test_guards_that_already_have_alternatives_are_merged_too() -> None:
    c, d = Literal(Condition("c", "C")), Literal(Condition("d", "D"))
    g = _graph(
        Edge(START, SUCCESS, None, Guard(((c, d), (c.negate(),)))),
        Edge(START, SUCCESS, None, Guard.all_of(c, d.negate())),
    )

    assert simplify_guards(g).edges == (Edge(START, SUCCESS, None),)


def test_ways_that_check_in_different_orders_are_still_merged() -> None:
    c, d = Literal(Condition("c", "C")), Literal(Condition("d", "D"))
    g = _graph(
        Edge(START, SUCCESS, None, Guard.all_of(c, d)),
        Edge(START, SUCCESS, None, Guard.all_of(d.negate(), c)),
    )

    assert [str(e.guard) for e in simplify_guards(g).edges] == ["C"]


def test_an_edge_that_can_never_be_taken_is_dropped() -> None:
    c = Literal(Condition("c", "C"))
    g = _graph(Edge(START, SUCCESS, None, Guard.all_of(c, c.negate())))

    assert simplify_guards(g).edges == ()


# ------------------------------------------ the step on a few guards alone ---


def test_any_of_merges_guards_that_leave_one_vertex() -> None:
    c, d, e = (Literal(Condition(f"{name}()", name)) for name in "CDE")
    guards = [Guard.all_of(c, d, e), Guard.all_of(c, d.negate()), Guard(((c.negate(), e), (c, e)))]
    order = check_order(guards)

    assert [condition.label for condition in order] == ["C", "D", "E"]
    assert str(any_of(guards[:2], order)) == "(C and not D) or (C and E)"
    assert str(any_of(guards, order)) == "(C and not D) or E"
    assert any_of([Guard.all_of(c), Guard.all_of(c.negate())], order) == Guard()
    assert any_of([Guard(), Guard.all_of(c)], order) == Guard()


def test_any_of_gives_one_form_for_one_truth_table() -> None:
    # The same function written two ways comes out the same, under one order.
    c, d = (Literal(Condition(f"{name}()", name)) for name in "CD")
    one = [Guard.all_of(c, d), Guard.all_of(c, d.negate()), Guard.all_of(c.negate(), d)]
    other = [Guard.all_of(d), Guard.all_of(d.negate(), c)]
    order = check_order(one + other)

    assert any_of(one, order) == any_of(other, order)
    assert str(any_of(one, order)) == "C or D"


def test_one_way_with_thousands_of_checks_is_simplified_without_deep_recursion() -> None:
    checks = "".join(f'<Condition ID="P{i}"/>' for i in range(1500))
    xml = f'<root><BehaviorTree ID="M"><Sequence>{checks}<A/></Sequence></BehaviorTree></root>'
    graph = build_graph(flatten(parse_string(xml)), max_paths=2000)

    simplified = simplify_guards(graph)

    start = next(e for e in simplified.edges if e.target == "a1")
    assert [str(literal) for literal in start.guard.alternatives[0]] == [
        f"P{i}" for i in range(1500)
    ]


def test_one_way_that_contradicts_itself_or_repeats_a_check_is_as_before() -> None:
    a, b = Condition("A()", "A"), Condition("B()", "B")

    assert any_of([Guard(((Literal(a, True), Literal(a, False)),))], [a]) == Guard()
    assert any_of([Guard(((Literal(b, False), Literal(a, True), Literal(b, False)),))], [a, b]) == (
        Guard(((Literal(a, True), Literal(b, False)),))
    )
