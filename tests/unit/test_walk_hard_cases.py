"""Walk: loops, reactive nodes and Parallel (ADR 0021).

Edges are written ``source -outcome-> target [guard]`` as in ``test_walk``.
An edge that starts a branch of a parallel region reads ``-branch 1->``.
"""

from __future__ import annotations

import pytest

from beehave.config import Config
from beehave.flatten import FlatTree, flatten
from beehave.graph import ActionGraph, Outcome, Region, VertexKind
from beehave.model import Node, NodeKind, Semantics
from beehave.parsers import parse_string
from beehave.parsers.btcpp_v4 import parse_string as parse_v4
from beehave.walk import build_graph
from tests.conftest import tree_xml

CONDITIONS = Config(conditions=frozenset({"C", "D"}))


def graph(body: str, *, max_paths: int = 1024) -> ActionGraph:
    return build_graph(
        flatten(parse_string(tree_xml(body), config=CONDITIONS)), max_paths=max_paths
    )


def graph_v4(body: str) -> ActionGraph:
    xml = f'<root BTCPP_format="4"><BehaviorTree ID="Main">{body}</BehaviorTree></root>'
    return build_graph(flatten(parse_v4(xml, config=CONDITIONS)))


def py_trees_graph(root: Node) -> ActionGraph:
    return build_graph(FlatTree("T", root, "py_trees"))


def act(name: str) -> Node:
    return Node(NodeKind.ACTION, name)


def check(name: str) -> Node:
    return Node(NodeKind.CONDITION, name)


def node(kind: NodeKind, semantics: Semantics, *children: Node, **ports: str) -> Node:
    return Node(kind, semantics.value, semantics, ports=ports, children=children)


def edges(g: ActionGraph) -> list[str]:
    out = []
    for e in g.edges:
        src, dst = g.vertex(e.source).label, g.vertex(e.target).label
        how = e.outcome.value if e.outcome else ""
        if e.branch is not None:
            how = f"branch {e.branch + 1}"
        arrow = f"-{how}->" if how else "->"
        guard = f" [{e.guard}]" if e.guard else ""
        out.append(f"{src} {arrow} {dst}{guard}")
    return out


def messages(g: ActionGraph) -> list[str]:
    return [d.message for d in g.diagnostics]


# ------------------------------------------------------------------- loops ---


def test_retry_is_a_failure_edge_back_while_attempts_remain() -> None:
    g = graph('<RetryUntilSuccessful num_attempts="3"><A/></RetryUntilSuccessful>')

    assert edges(g) == [
        "START -> A",
        "A -success-> SUCCESS",
        "A -failure-> A [fewer than 3 attempts failed]",
        "A -failure-> FAILURE [3 attempts failed]",
    ]
    assert not g.diagnostics


def test_repeat_is_a_success_edge_back_while_cycles_remain() -> None:
    g = graph('<Repeat num_cycles="2"><A/></Repeat>')

    assert edges(g) == [
        "START -> A",
        "A -success-> A [fewer than 2 cycles done]",
        "A -success-> SUCCESS [2 cycles done]",
        "A -failure-> FAILURE",
    ]
    assert not g.diagnostics


def test_a_loop_goes_back_to_the_first_action_of_its_child() -> None:
    g = graph(
        '<RetryUntilSuccessful num_attempts="2"><Sequence><A/><B/></Sequence>'
        "</RetryUntilSuccessful>"
    )

    assert edges(g) == [
        "START -> A",
        "A -success-> B",
        "A -failure-> A [fewer than 2 attempts failed]",
        "A -failure-> FAILURE [2 attempts failed]",
        "B -success-> SUCCESS",
        "B -failure-> A [fewer than 2 attempts failed]",
        "B -failure-> FAILURE [2 attempts failed]",
    ]


def test_conditions_on_the_way_back_are_guards() -> None:
    g = graph('<Repeat num_cycles="2"><Sequence><C/><A/></Sequence></Repeat>')

    assert edges(g) == [
        "START -> A [C]",
        "START -> FAILURE [not C]",
        "A -success-> A [fewer than 2 cycles done and C]",
        "A -success-> FAILURE [fewer than 2 cycles done and not C]",
        "A -success-> SUCCESS [2 cycles done]",
        "A -failure-> FAILURE",
    ]


def test_the_count_is_a_check_made_by_the_loop() -> None:
    g = graph(
        '<Sequence><RetryUntilSuccessful name="twice" num_attempts="2"><A/>'
        "</RetryUntilSuccessful></Sequence>"
    )

    left = g.edges[2].guard.literals[0]
    assert (left.condition.key, left.positive) == ("RetryUntilSuccessful@Sequence/twice#2", True)
    assert left.condition.node is not None
    assert left.condition.node.path == "Sequence/twice"
    assert g.edges[3].guard.literals[0] == left.negate()


@pytest.mark.parametrize(
    ("body", "start"),
    [
        ('<RetryUntilSuccessful num_attempts="1"><A/></RetryUntilSuccessful>', "START -> A"),
        ('<Repeat num_cycles="1"><A/></Repeat>', "START -> A"),
    ],
)
def test_a_loop_of_one_pass_is_exactly_its_child(body: str, start: str) -> None:
    g = graph(body)

    assert edges(g) == [start, "A -success-> SUCCESS", "A -failure-> FAILURE"]
    assert not g.diagnostics


@pytest.mark.parametrize(
    ("body", "start"),
    [
        ('<RetryUntilSuccessful num_attempts="0"><A/></RetryUntilSuccessful>', "START -> FAILURE"),
        ('<Repeat num_cycles="0"><A/></Repeat>', "START -> SUCCESS"),
    ],
)
def test_a_loop_of_no_pass_never_runs_its_child(body: str, start: str) -> None:
    g = graph(body)

    assert edges(g)[0] == start
    assert [v.label for v in g.actions] == ["A"]  # still a box, with no edge into it
    assert not any(e.target == "a1" for e in g.edges)


def test_an_endless_retry_never_fails() -> None:
    g = graph('<RetryUntilSuccessful num_attempts="-1"><A/></RetryUntilSuccessful>')

    assert edges(g) == ["START -> A", "A -success-> SUCCESS", "A -failure-> A"]
    assert not g.diagnostics


def test_an_endless_repeat_never_succeeds() -> None:
    g = graph('<Sequence><Repeat num_cycles="-1"><A/></Repeat><B/></Sequence>')

    assert edges(g)[:3] == ["START -> A", "A -success-> A", "A -failure-> FAILURE"]
    assert not any(e.target == "a2" for e in g.edges)


def test_keep_running_until_failure_never_succeeds() -> None:
    g = graph("<KeepRunningUntilFailure><A/></KeepRunningUntilFailure>")

    assert edges(g) == ["START -> A", "A -success-> A", "A -failure-> FAILURE"]
    assert not g.diagnostics


def test_nested_loops_keep_their_own_counts() -> None:
    g = graph(
        '<Repeat num_cycles="2"><RetryUntilSuccessful num_attempts="3"><A/>'
        "</RetryUntilSuccessful></Repeat>"
    )

    assert edges(g) == [
        "START -> A",
        "A -success-> A [fewer than 2 cycles done]",
        "A -success-> SUCCESS [2 cycles done]",
        "A -failure-> A [fewer than 3 attempts failed]",
        "A -failure-> FAILURE [3 attempts failed]",
    ]


NESTED = (
    '<Fallback><RetryUntilSuccessful{outer} num_attempts="3">'
    '<RetryUntilSuccessful{inner} num_attempts="{n}"><A/></RetryUntilSuccessful>'
    "</RetryUntilSuccessful><B/></Fallback>"
)


def test_two_loops_of_one_kind_around_an_action_say_which_count_is_whose() -> None:
    g = graph(NESTED.format(outer="", inner="", n=3))

    # Unqualified, the second line would read "3 attempts failed and fewer
    # than 3 attempts failed", and the third would show one check for two.
    outer = "Fallback/RetryUntilSuccessful"
    inner = "Fallback/RetryUntilSuccessful/RetryUntilSuccessful"
    assert edges(g) == [
        "START -> A",
        "A -success-> SUCCESS",
        f"A -failure-> A [{inner}: fewer than 3 attempts failed]",
        f"A -failure-> A [{inner}: 3 attempts failed and {outer}: fewer than 3 attempts failed]",
        f"A -failure-> B [{inner}: 3 attempts failed and {outer}: 3 attempts failed]",
        "B -success-> SUCCESS",
        "B -failure-> FAILURE",
    ]
    # The checks themselves are what they were: only how they read changed.
    assert [lit.condition.key for lit in g.edges[4].guard.literals] == [
        f"RetryUntilSuccessful@{inner}#3",
        f"RetryUntilSuccessful@{outer}#3",
    ]


def test_nested_loops_are_told_apart_by_their_names_when_they_have_one() -> None:
    g = graph(NESTED.format(outer=' name="mission"', inner=' name="leg"', n=3))

    assert edges(g)[2:5] == [
        "A -failure-> A [leg: fewer than 3 attempts failed]",
        "A -failure-> A [leg: 3 attempts failed and mission: fewer than 3 attempts failed]",
        "A -failure-> B [leg: 3 attempts failed and mission: 3 attempts failed]",
    ]


def test_nested_loops_with_one_name_for_both_are_told_apart_by_their_paths() -> None:
    g = graph(NESTED.format(outer=' name="try"', inner=' name="try"', n=3))

    assert edges(g)[3] == (
        "A -failure-> A [Fallback/try/try: 3 attempts failed and "
        "Fallback/try: fewer than 3 attempts failed]"
    )


def test_nested_loops_with_different_counts_are_told_apart_too() -> None:
    # "2 attempts failed and fewer than 3 attempts failed" reads like one count.
    g = graph(NESTED.format(outer=' name="mission"', inner=' name="leg"', n=2))

    assert edges(g)[3] == (
        "A -failure-> A [leg: 2 attempts failed and mission: fewer than 3 attempts failed]"
    )


def test_the_count_of_a_single_loop_reads_as_before() -> None:
    alone = graph('<RetryUntilSuccessful name="leg" num_attempts="3"><A/></RetryUntilSuccessful>')
    beside = graph(
        '<Sequence><RetryUntilSuccessful num_attempts="3"><A/></RetryUntilSuccessful>'
        '<RetryUntilSuccessful num_attempts="3"><B/></RetryUntilSuccessful></Sequence>'
    )
    # A loop that goes round once, or for ever, has no count to mix up.
    around_one = graph(
        '<RetryUntilSuccessful num_attempts="1"><RetryUntilSuccessful num_attempts="3"><A/>'
        "</RetryUntilSuccessful></RetryUntilSuccessful>"
    )
    around_forever = graph(
        '<RetryUntilSuccessful num_attempts="-1"><RetryUntilSuccessful num_attempts="3"><A/>'
        "</RetryUntilSuccessful></RetryUntilSuccessful>"
    )

    for g in (alone, beside, around_one, around_forever):
        labels = {str(lit) for e in g.edges for lit in e.guard.literals}
        assert labels <= {"fewer than 3 attempts failed", "3 attempts failed"}
        assert labels


def test_a_count_read_from_the_blackboard_is_reported() -> None:
    g = graph('<RetryUntilSuccessful num_attempts="{n}"><A/></RetryUntilSuccessful>')

    assert edges(g) == ["START -> A", "A -success-> SUCCESS", "A -failure-> FAILURE"]
    assert messages(g) == [
        (
            "RetryUntilSuccessful: its count is not a number written in the tree; the loop is "
            "folded into a note and the loop edge is not shown"
        )
    ]


def test_going_round_without_an_action_is_a_wait_not_an_edge() -> None:
    # While C does not hold the retry waits, or spins until its count runs out.
    endless = graph(
        '<Sequence><RetryUntilSuccessful num_attempts="-1"><C/></RetryUntilSuccessful><A/>'
        "</Sequence>"
    )
    bounded = graph(
        '<RetryUntilSuccessful num_attempts="3"><Sequence><C/><A/></Sequence>'
        "</RetryUntilSuccessful>"
    )

    assert edges(endless)[0:1] == ["START -> A [C]"]
    assert [e for e in edges(endless) if e.startswith("START")] == ["START -> A [C]"]
    assert edges(bounded) == [
        "START -> A [C]",
        "START -> FAILURE [not C and 3 attempts failed]",
        "A -success-> SUCCESS",
        "A -failure-> A [fewer than 3 attempts failed and C]",
        "A -failure-> FAILURE [3 attempts failed]",
    ]
    assert not endless.diagnostics
    assert not bounded.diagnostics


def test_a_loop_that_only_ever_goes_round_has_no_edge() -> None:
    g = graph(
        "<Sequence><KeepRunningUntilFailure><AlwaysSuccess/></KeepRunningUntilFailure><A/>"
        "</Sequence>"
    )

    assert not any(e.source == "start" for e in g.edges)


def test_a_condition_checked_again_after_a_wait_is_reported() -> None:
    g = graph(
        '<Sequence><C/><RetryUntilSuccessful num_attempts="-1"><Inverter><C/></Inverter>'
        "</RetryUntilSuccessful><A/></Sequence>"
    )

    assert [e for e in edges(g) if e.startswith("START")] == ["START -> FAILURE [not C]"]
    assert messages(g) == [
        (
            "RetryUntilSuccessful: a condition checked before this loop is checked again after it "
            "started, with no action in between; when the loop waits between two passes the "
            "answers can differ, and only the case where they agree is drawn"
        )
    ]


def test_too_many_paths_round_a_loop_are_capped() -> None:
    g = graph(
        '<Repeat num_cycles="2"><Fallback><Sequence><C/><A/></Sequence><Sequence><D/><B/>'
        "</Sequence></Fallback></Repeat>",
        max_paths=2,
    )

    assert "too-many-paths" in {d.code for d in g.diagnostics}
    assert all(len(g.outgoing(v.id)) <= 4 for v in g.actions)


# -------------------------------------------------------- memory sequences ---


def test_a_retried_memory_sequence_resumes_at_the_child_that_failed() -> None:
    g = graph(
        '<RetryUntilSuccessful num_attempts="2"><SequenceStar><A/><B/></SequenceStar>'
        "</RetryUntilSuccessful>"
    )

    assert edges(g) == [
        "START -> A",
        "A -success-> B",
        "A -failure-> A [fewer than 2 attempts failed]",
        "A -failure-> FAILURE [2 attempts failed]",
        "B -success-> SUCCESS",
        "B -failure-> B [fewer than 2 attempts failed]",
        "B -failure-> FAILURE [2 attempts failed]",
    ]
    assert not g.diagnostics


def test_a_retried_memory_sequence_resumes_through_a_subtree() -> None:
    xml = (
        '<root main_tree_to_execute="T"><BehaviorTree ID="T">'
        '<RetryUntilSuccessful num_attempts="-1"><SubTree ID="Steps"/></RetryUntilSuccessful>'
        '</BehaviorTree><BehaviorTree ID="Steps"><SequenceStar><A/><B/></SequenceStar>'
        "</BehaviorTree></root>"
    )
    g = build_graph(flatten(parse_string(xml)))

    assert "B -failure-> B" in edges(g)
    assert g.vertex("a2").subtrees == ("Steps",)
    assert not g.diagnostics


def test_a_repeated_memory_sequence_starts_again_from_its_first_child() -> None:
    g = graph('<Repeat num_cycles="2"><SequenceStar><A/><B/></SequenceStar></Repeat>')

    assert "B -success-> A [fewer than 2 cycles done]" in edges(g)
    assert not g.diagnostics  # a failure leaves the loop, a success resets the sequence


def test_a_py_trees_memory_sequence_starts_again_from_its_first_child() -> None:
    sequence = node(NodeKind.CONTROL, Semantics.SEQUENCE_WITH_MEMORY, act("A"), act("B"))
    g = py_trees_graph(node(NodeKind.DECORATOR, Semantics.RETRY, sequence))

    assert "B -failure-> A" in edges(g)
    assert not g.diagnostics


def test_a_memory_sequence_deeper_in_a_loop_is_reported() -> None:
    g = graph(
        '<Repeat num_cycles="2"><ForceSuccess><SequenceStar><A/><B/></SequenceStar>'
        "</ForceSuccess></Repeat>"
    )

    assert messages(g) == [
        (
            "SequenceStar: when a loop or a reactive node ticks it again after a failure, it "
            "resumes at the child that failed; the edges back into it are drawn to its first child"
        )
    ]


def test_a_memory_sequence_under_two_loops_is_reported() -> None:
    g = graph(
        '<Repeat num_cycles="2"><RetryUntilSuccessful num_attempts="2"><SequenceStar><A/><B/>'
        "</SequenceStar></RetryUntilSuccessful></Repeat>"
    )

    assert [d.node_type for d in g.diagnostics] == ["SequenceStar"]
    assert "B -failure-> A [fewer than 2 attempts failed]" in edges(g)


# ---------------------------------------------------------- reactive nodes ---


def test_a_reactive_sequence_halts_its_action_when_a_condition_fails() -> None:
    g = graph("<ReactiveSequence><C/><A/></ReactiveSequence>")

    assert edges(g) == [
        "START -> A [C]",
        "START -> FAILURE [not C]",
        "A -success-> SUCCESS",
        "A -failure-> FAILURE",
        "A -halted-> FAILURE [not C]",
    ]
    assert g.edges[-1].outcome is Outcome.HALTED
    assert not g.diagnostics


def test_a_reactive_fallback_halts_its_action_when_a_condition_succeeds() -> None:
    g = graph("<ReactiveFallback><C/><A/></ReactiveFallback>")

    assert edges(g) == [
        "START -> SUCCESS [C]",
        "START -> A [not C]",
        "A -success-> SUCCESS",
        "A -failure-> FAILURE",
        "A -halted-> SUCCESS [C]",
    ]
    assert not g.diagnostics


def test_a_halted_action_goes_where_the_reactive_node_goes() -> None:
    g = graph("<Fallback><ReactiveSequence><C/><D/><A/></ReactiveSequence><B/></Fallback>")

    assert [e for e in edges(g) if e.startswith("A -halted")] == [
        "A -halted-> B [C and not D]",
        "A -halted-> B [not C]",
    ]


def test_a_failsafe_halts_the_mission_and_the_mission_resumes_when_it_clears() -> None:
    g = graph(
        "<ReactiveFallback><ReactiveSequence><C/><Land/></ReactiveSequence>"
        "<Sequence><A/><B/></Sequence></ReactiveFallback>"
    )

    assert edges(g) == [
        "START -> Land [C]",
        "START -> A [not C]",
        "Land -success-> SUCCESS",
        "Land -failure-> A",
        "Land -halted-> A [not C]",
        "A -success-> B",
        "A -failure-> FAILURE",
        "A -halted-> Land [C]",
        "B -success-> SUCCESS",
        "B -failure-> FAILURE",
        "B -halted-> Land [C]",
    ]
    assert not g.diagnostics


def test_the_outer_reactive_node_checks_first() -> None:
    g = graph(
        "<ReactiveSequence><C/><ReactiveFallback><D/><A/></ReactiveFallback></ReactiveSequence>"
    )

    assert [e for e in edges(g) if e.startswith("A -halted")] == [
        "A -halted-> SUCCESS [C and D]",
        "A -halted-> FAILURE [not C]",
    ]


def test_children_after_the_one_that_runs_do_not_halt_it() -> None:
    g = graph("<ReactiveSequence><A/><C/></ReactiveSequence>")

    assert not any(e.outcome is Outcome.HALTED for e in g.edges)
    assert not g.diagnostics


def test_a_recovery_action_behind_a_check_halts_the_one_that_runs() -> None:
    g = graph("<ReactiveSequence><Fallback><C/><Fix/></Fallback><A/></ReactiveSequence>")

    assert "A -halted-> Fix [not C]" in edges(g)
    assert "Fix -success-> A" in edges(g)
    assert not g.diagnostics


def test_bt_cpp_v4_and_py_trees_reactive_nodes_get_the_same_edges() -> None:
    v4 = graph_v4("<ReactiveSequence><C/><A/></ReactiveSequence>")
    py = py_trees_graph(node(NodeKind.CONTROL, Semantics.REACTIVE_SEQUENCE, check("C"), act("A")))

    assert edges(v4) == edges(graph("<ReactiveSequence><C/><A/></ReactiveSequence>"))
    assert edges(py)[-1] == "A -halted-> FAILURE [not C]"


def test_a_loop_that_waits_a_tick_goes_back_past_the_reactive_checks() -> None:
    g = graph(
        "<ReactiveSequence><C/><KeepRunningUntilFailure><A/></KeepRunningUntilFailure>"
        "</ReactiveSequence>"
    )

    assert edges(g) == [
        "START -> A [C]",
        "START -> FAILURE [not C]",
        "A -success-> A [C]",
        "A -success-> FAILURE [not C]",
        "A -failure-> FAILURE",
        "A -halted-> FAILURE [not C]",
    ]
    assert not g.diagnostics


def test_a_bt_cpp_retry_goes_round_within_the_tick_and_a_py_trees_one_on_the_next() -> None:
    retry = node(NodeKind.DECORATOR, Semantics.RETRY, act("A"), num_failures="2")
    py = py_trees_graph(node(NodeKind.CONTROL, Semantics.REACTIVE_SEQUENCE, check("C"), retry))
    v3 = graph(
        '<ReactiveSequence><C/><RetryUntilSuccessful num_attempts="2"><A/>'
        "</RetryUntilSuccessful></ReactiveSequence>"
    )

    assert "A -failure-> A [fewer than 2 attempts failed]" in edges(v3)
    assert "A -failure-> A [fewer than 2 attempts failed and C]" in edges(py)
    assert "A -failure-> FAILURE [fewer than 2 attempts failed and not C]" in edges(py)
    assert not v3.diagnostics
    assert not py.diagnostics


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (
            "<ReactiveSequence><A/><B/></ReactiveSequence>",
            "its earlier children end it or start an action on every tick",
        ),
        (
            "<ReactiveSequence><Sequence><C/><A/></Sequence><B/></ReactiveSequence>",
            "its earlier children end it or start an action on every tick",
        ),
        (
            "<ReactiveFallback><SequenceStar><C/><D/></SequenceStar><A/></ReactiveFallback>",
            "a child before the one that runs resumes where it failed",
        ),
        (
            (
                '<ReactiveSequence><RetryUntilSuccessful num_attempts="-1"><C/>'
                "</RetryUntilSuccessful><A/></ReactiveSequence>"
            ),
            "a child before the one that runs can wait without running an action",
        ),
        (
            (
                '<ReactiveFallback><Sequence><C/><Parallel success_threshold="2"><A/><D/>'
                "</Parallel></Sequence><B/></ReactiveFallback>"
            ),
            "a child before the one that runs starts a parallel node that can end in the same tick",
        ),
        (
            # Found by the property test: the region that can end at once is a
            # branch of the one the reactive node starts. The inner one fails on
            # D in the tick it starts, and takes the outer one with it.
            (
                '<ReactiveFallback><Sequence><C/><Parallel success_threshold="2"><A/>'
                '<Parallel success_threshold="2"><E/><D/></Parallel>'
                "</Parallel></Sequence><B/></ReactiveFallback>"
            ),
            "a child before the one that runs starts a parallel node that can end in the same tick",
        ),
    ],
)
def test_reactive_nodes_that_cannot_be_drawn_exactly_are_reported(body: str, reason: str) -> None:
    g = graph(body)

    assert [d.code for d in g.diagnostics] == ["approximated"]
    assert reason in messages(g)[0]
    assert "with no edges for halted actions" in messages(g)[0]
    assert not any(e.outcome is Outcome.HALTED for e in g.edges)


IDLE_REGION = "it can end in the tick it starts without running an action"


@pytest.mark.parametrize(
    "body",
    [
        # The check fails the region before A starts, and the retry starts it again.
        (
            '<RetryUntilSuccessful num_attempts="-1"><Parallel success_threshold="2"><C/><A/>'
            "</Parallel></RetryUntilSuccessful>"
        ),
        (
            '<RetryUntilSuccessful num_attempts="3"><Parallel success_threshold="2"><C/><A/>'
            "</Parallel></RetryUntilSuccessful>"
        ),
        # The check succeeds the region before A starts, and the repeat starts it again.
        '<Repeat num_cycles="-1"><Parallel success_threshold="1"><C/><A/></Parallel></Repeat>',
        # Through a second region that can end at once.
        (
            '<RetryUntilSuccessful num_attempts="-1"><Fallback>'
            '<Parallel success_threshold="2"><C/><A/></Parallel>'
            '<Parallel success_threshold="2"><D/><B/></Parallel>'
            "</Fallback></RetryUntilSuccessful>"
        ),
    ],
)
def test_a_loop_round_a_region_that_can_end_without_an_action_is_reported(body: str) -> None:
    # A way round a loop that runs no action is a wait, not a transition. Inside
    # one edge the walk drops it; through a region's vertex it cannot.
    g = graph(body)

    assert g.regions
    assert {d.code for d in g.diagnostics} == {"approximated"}
    assert all(IDLE_REGION in message for message in messages(g))
    assert all(d.node_type == "Parallel" for d in g.diagnostics)


@pytest.mark.parametrize(
    "body",
    [
        # An action starts before the check is made: every way round runs one.
        (
            '<RetryUntilSuccessful num_attempts="-1"><Parallel success_threshold="2"><A/><C/>'
            "</Parallel></RetryUntilSuccessful>"
        ),
        # The check alone cannot fail a region that needs two failures.
        (
            '<RetryUntilSuccessful num_attempts="-1">'
            '<Parallel success_threshold="1" failure_threshold="2"><C/><A/></Parallel>'
            "</RetryUntilSuccessful>"
        ),
        # It can end at once, but nothing starts it again.
        '<Sequence><Parallel success_threshold="2"><C/><A/></Parallel><B/></Sequence>',
        # It fails at once, and the repeat only goes round on a success.
        '<Repeat num_cycles="-1"><Parallel success_threshold="2"><C/><A/></Parallel></Repeat>',
    ],
)
def test_a_region_whose_every_way_round_runs_an_action_is_exact(body: str) -> None:
    g = graph(body)

    assert g.regions
    assert not g.diagnostics


def test_a_loop_that_can_go_round_idle_under_a_reactive_node_is_reported() -> None:
    g = graph(
        '<ReactiveSequence><C/><RetryUntilSuccessful num_attempts="3"><Sequence><D/><A/>'
        "</Sequence></RetryUntilSuccessful></ReactiveSequence>"
    )

    assert messages(g) == [
        (
            "RetryUntilSuccessful: it can go round without running an action; a reactive node "
            "above can halt it between two passes, and no edge shows that"
        )
    ]
    assert "A -halted-> FAILURE [not C]" in edges(g)


def test_a_precondition_that_waits_under_a_reactive_node_is_reported() -> None:
    g = graph_v4(
        '<ReactiveSequence><C/><Precondition if="ready" else="RUNNING"><A/></Precondition>'
        "</ReactiveSequence>"
    )

    assert messages(g) == [
        (
            "Precondition: a reactive node above can halt it while it waits for its script, and "
            "no edge shows that"
        )
    ]


# ---------------------------------------------------------------- parallel ---


def test_parallel_is_a_region_with_a_branch_per_child() -> None:
    g = graph('<Sequence><Parallel success_threshold="2"><A/><B/></Parallel><X/></Sequence>')

    assert [(v.id, v.kind.value, v.label, v.region) for v in g.vertices] == [
        ("start", "start", "START", None),
        ("r1", "parallel", "Parallel", None),
        ("a1", "action", "A", "r1"),
        ("a2", "action", "B", "r1"),
        ("r1_success", "branch_success", "branch succeeded", "r1"),
        ("r1_failure", "branch_failure", "branch failed", "r1"),
        ("a3", "action", "X", None),
        ("success", "success", "SUCCESS", None),
        ("failure", "failure", "FAILURE", None),
    ]
    assert edges(g) == [
        "START -> Parallel",
        "Parallel -branch 1-> A",
        "Parallel -branch 2-> B",
        "Parallel -success-> X",
        "Parallel -failure-> FAILURE",
        "A -success-> branch succeeded",
        "A -failure-> branch failed",
        "B -success-> branch succeeded",
        "B -failure-> branch failed",
        "X -success-> SUCCESS",
        "X -failure-> FAILURE",
    ]
    assert g.regions == (Region("r1", branches=2, success=2, failure=1),)
    assert g.vertex("r1").notes == (
        "succeeds when all 2 branches succeed",
        "fails when 1 branch fails",
    )
    assert [v.id for v in g.members("r1")] == ["a1", "a2", "r1_success", "r1_failure"]
    assert g.vertex_at("Sequence/Parallel") == g.vertex("r1")
    assert not g.diagnostics


@pytest.mark.parametrize(
    ("ports", "region", "notes"),
    [
        (
            'success_threshold="1"',
            Region("r1", 3, success=1, failure=1),
            ("succeeds when 1 of 3 branches succeed", "fails when 1 branch fails"),
        ),
        (
            'success_threshold="2" failure_threshold="3"',
            # Two failures leave too few children for two successes.
            Region("r1", 3, success=2, failure=2),
            ("succeeds when 2 of 3 branches succeed", "fails when 2 branches fail"),
        ),
        (
            'success_threshold="-2" failure_threshold="-1"',
            Region("r1", 3, success=2, failure=2),
            ("succeeds when 2 of 3 branches succeed", "fails when 2 branches fail"),
        ),
        (
            'success_threshold="1" failure_threshold="3"',
            Region("r1", 3, success=1, failure=3),
            ("succeeds when 1 of 3 branches succeed", "fails when 3 branches fail"),
        ),
    ],
)
def test_the_thresholds_say_when_the_region_ends(
    ports: str, region: Region, notes: tuple[str, ...]
) -> None:
    g = graph(f"<Parallel {ports}><A/><B/><X/></Parallel>")

    assert g.regions == (region,)
    assert g.vertex("r1").notes == notes


def test_bt_cpp_v4_parallel_defaults_to_all_children() -> None:
    g = graph_v4("<Parallel><A/><B/></Parallel>")

    assert g.regions == (Region("r1", 2, success=2, failure=1),)
    assert not g.diagnostics


def test_parallel_all_waits_for_every_branch() -> None:
    g = graph_v4('<ParallelAll max_failures="2"><A/><B/><X/></ParallelAll>')

    assert g.regions == (Region("r1", 3, success=2, failure=2, waits_for_all=True),)
    assert g.vertex("r1").notes == ("waits for all 3 branches", "fails when 2 branches fail")
    assert not g.diagnostics


def test_a_branch_keeps_its_own_edges_and_guards() -> None:
    g = graph(
        '<Parallel success_threshold="2"><Sequence><C/><A/><B/></Sequence>'
        "<Inverter><X/></Inverter></Parallel>"
    )

    assert edges(g) == [
        "START -> Parallel",
        "Parallel -branch 1-> A [C]",
        "Parallel -branch 1-> branch failed [not C]",
        "Parallel -branch 2-> X",
        "Parallel -success-> SUCCESS",
        "Parallel -failure-> FAILURE",
        "A -success-> B",
        "A -failure-> branch failed",
        "B -success-> branch succeeded",
        "B -failure-> branch failed",
        "X -success-> branch failed",
        "X -failure-> branch succeeded",
    ]


def test_a_parallel_whose_children_only_check_is_a_guard() -> None:
    g = graph(
        '<Sequence><Parallel success_threshold="1" failure_threshold="2"><C/><D/></Parallel><A/>'
        "</Sequence>"
    )

    assert edges(g)[:3] == [
        "START -> A [C]",
        "START -> A [not C and D]",
        "START -> FAILURE [not C and not D]",
    ]
    assert not g.regions
    assert not g.diagnostics


def test_a_parallel_with_one_child_is_exactly_its_child() -> None:
    g = graph('<Parallel success_threshold="1"><A/></Parallel>')

    assert edges(g) == ["START -> A", "A -success-> SUCCESS", "A -failure-> FAILURE"]
    assert not g.regions


def test_regions_nest() -> None:
    g = graph(
        '<Parallel success_threshold="2"><A/><Parallel success_threshold="1"><B/><X/></Parallel>'
        "</Parallel>"
    )

    assert [(v.id, v.region) for v in g.vertices if v.region or v.kind is VertexKind.PARALLEL] == [
        ("r1", None),
        ("a1", "r1"),
        ("r2", "r1"),
        ("a2", "r2"),
        ("a3", "r2"),
        ("r2_success", "r2"),
        ("r2_failure", "r2"),
        ("r1_success", "r1"),
        ("r1_failure", "r1"),
    ]
    # The inner region ends a branch of the outer one.
    assert [(e.source, e.outcome, e.target) for e in g.outgoing("r2") if e.outcome] == [
        ("r2", Outcome.SUCCESS, "r1_success"),
        ("r2", Outcome.FAILURE, "r1_failure"),
    ]
    assert [(e.branch, e.target) for e in g.outgoing("r1") if e.branch is not None] == [
        (0, "a1"),
        (1, "r2"),
    ]


def test_a_loop_round_a_region_leads_back_to_the_region() -> None:
    g = graph(
        '<RetryUntilSuccessful num_attempts="2"><Parallel success_threshold="2"><A/><B/>'
        "</Parallel></RetryUntilSuccessful>"
    )

    assert [e for e in edges(g) if e.startswith("Parallel -failure")] == [
        "Parallel -failure-> Parallel [fewer than 2 attempts failed]",
        "Parallel -failure-> FAILURE [2 attempts failed]",
    ]


def test_a_reactive_node_halts_a_region_as_a_whole() -> None:
    g = graph(
        '<ReactiveSequence><C/><Parallel success_threshold="2"><A/><B/></Parallel>'
        "</ReactiveSequence>"
    )

    assert [e for e in edges(g) if "-halted->" in e] == ["Parallel -halted-> FAILURE [not C]"]
    assert not g.diagnostics


def test_a_reactive_node_inside_a_branch_halts_within_the_branch() -> None:
    g = graph(
        '<Parallel success_threshold="2"><ReactiveSequence><C/><A/></ReactiveSequence><B/>'
        "</Parallel>"
    )

    assert [e for e in edges(g) if "-halted->" in e] == ["A -halted-> branch failed [not C]"]
    assert not g.diagnostics


def test_a_loop_that_waits_in_a_branch_makes_the_parallel_a_region() -> None:
    # The check may take ticks while the other child's turn comes.
    g = graph(
        '<Parallel success_threshold="2"><RetryUntilSuccessful num_attempts="-1"><C/>'
        "</RetryUntilSuccessful><D/></Parallel>"
    )

    assert edges(g) == [
        "START -> Parallel",
        "Parallel -branch 1-> branch succeeded [C]",
        "Parallel -branch 2-> branch succeeded [D]",
        "Parallel -branch 2-> branch failed [not D]",
        "Parallel -success-> SUCCESS",
        "Parallel -failure-> FAILURE",
    ]


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("<Parallel><A/><B/></Parallel>", "it has no success_threshold"),
        (
            '<Parallel success_threshold="3"><A/><B/></Parallel>',
            "its thresholds are not numbers between 1 and its number of children",
        ),
        (
            '<Parallel success_threshold="{n}"><A/><B/></Parallel>',
            "its thresholds are not numbers between 1 and its number of children",
        ),
        (
            '<Parallel success_threshold="1" failure_threshold="0"><A/><B/></Parallel>',
            "its thresholds are not numbers between 1 and its number of children",
        ),
    ],
)
def test_parallels_that_cannot_be_drawn_exactly_are_reported(body: str, reason: str) -> None:
    g = graph(body)

    assert [d.code for d in g.diagnostics] == ["approximated"]
    assert reason in messages(g)[0]
    assert messages(g)[0].endswith("children are shown as if they ran one after another")
    assert edges(g)[:2] == ["START -> A", "A -success-> B"]
    assert not g.regions


def test_a_parallel_with_a_child_that_may_skip_is_a_region_and_reported() -> None:
    g = graph_v4('<Parallel><A _skipIf="x"/><B/></Parallel>')

    assert messages(g) == [
        (
            "Parallel: a child may be skipped; it is drawn as if a skipped child waited, and "
            "the node itself as never skipped"
        )
    ]
    assert edges(g)[:3] == [
        "START -> Parallel",
        "Parallel -branch 1-> A [!x]",
        "Parallel -branch 2-> B",
    ]


def test_a_parallel_whose_children_may_all_skip_is_walked_in_order() -> None:
    g = graph_v4('<Parallel><A _skipIf="x"/><B _skipIf="y"/></Parallel>')

    assert "every child may be skipped" in messages(g)[0]
    assert edges(g)[0] == "START -> SUCCESS [x and y]"
    assert not g.regions


def test_parallel_all_with_a_bad_limit_is_reported() -> None:
    g = graph_v4('<ParallelAll max_failures="5"><A/><B/></ParallelAll>')

    assert "max_failures is not a number between 1 and its number of children" in messages(g)[0]


def test_py_trees_parallels_stay_approximated() -> None:
    g = py_trees_graph(node(NodeKind.CONTROL, Semantics.PARALLEL, act("A"), act("B")))

    assert messages(g) == [
        (
            "parallel: py_trees parallel policies are not drawn as a region yet; children are "
            "shown as if they ran one after another"
        )
    ]


def test_a_parallel_all_whose_children_only_check_counts_them_all() -> None:
    g = graph_v4('<ParallelAll max_failures="2"><C/><D/><C/></ParallelAll>')

    # Every child is ticked; C counts twice, so it decides.
    assert edges(g) == [
        "START -> SUCCESS [C and D]",
        "START -> SUCCESS [C and not D]",
        "START -> FAILURE [not C and D]",
        "START -> FAILURE [not C and not D]",
    ]
    assert not g.diagnostics


def test_a_region_reached_on_both_skip_tracks_is_one_region() -> None:
    g = graph_v4(
        '<Sequence><Precondition if="go" else="SKIPPED"><Parallel><A/><B/></Parallel>'
        "</Precondition></Sequence>"
    )

    assert edges(g)[:2] == ["START -> Parallel [go]", "START -> SKIPPED [!go]"]
    assert not g.diagnostics


def test_a_region_whose_exits_depend_on_skipped_siblings_is_reported() -> None:
    g = graph_v4(
        '<Sequence><Repeat num_cycles="2"><Precondition if="go" else="SKIPPED">'
        "<Parallel><A/><B/></Parallel></Precondition></Repeat></Sequence>"
    )

    assert (
        "Parallel: what follows depends on whether earlier siblings were skipped; "
        "only one case is drawn"
    ) in messages(g)
    assert len(g.regions) == 1


def test_a_retried_memory_sequence_with_a_child_that_may_skip_is_reported() -> None:
    g = graph_v4(
        '<RetryUntilSuccessful num_attempts="2"><SequenceWithMemory><A/><B _skipIf="x"/>'
        "</SequenceWithMemory></RetryUntilSuccessful>"
    )

    assert [d.node_type for d in g.diagnostics] == ["SequenceWithMemory"]
    assert "B -failure-> A [fewer than 2 attempts failed]" in edges(g)


def test_a_memory_sequence_in_a_region_inside_a_loop_is_reported() -> None:
    # The region does not halt a branch that already failed, so the sequence
    # still resumes at the child that failed when the loop starts the region again.
    g = graph(
        '<RetryUntilSuccessful num_attempts="2"><Parallel success_threshold="2">'
        "<SequenceStar><A/><B/></SequenceStar><X/></Parallel></RetryUntilSuccessful>"
    )

    assert [d.node_type for d in g.diagnostics] == ["SequenceStar"]
