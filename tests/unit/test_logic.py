"""Boolean minimisation: the result is equivalent, prime and irredundant."""

from __future__ import annotations

from itertools import product

from hypothesis import given, settings
from hypothesis import strategies as st

from beehave.logic import Cube, holds, minimise, variables

A, B, C, D = 0, 1, 2, 3


def cube(*literals: int) -> Cube:
    """``cube(A, -B)`` is ``a and not b``; variables count from 1 in this helper only."""
    return tuple(sorted((abs(lit) - 1, lit > 0) for lit in literals))


def table(cubes: list[Cube], count: int) -> list[bool]:
    return [holds(cubes, values) for values in product([False, True], repeat=count)]


def test_a_variable_checked_both_ways_cancels() -> None:
    assert minimise([cube(1, 2), cube(1, -2)]) == [cube(1)]


def test_a_cube_inside_another_is_absorbed() -> None:
    assert minimise([cube(1), cube(1, 2)]) == [cube(1)]
    assert minimise([cube(1, 2), cube(1)]) == [cube(1)]


def test_a_literal_another_cube_makes_pointless_is_dropped() -> None:
    # "a, or else b" is "a or b".
    assert minimise([cube(1), cube(-1, 2)]) == [cube(1), cube(2)]


def test_a_redundant_consensus_cube_is_dropped() -> None:
    # (a and b) or (not a and c) or (b and c): the last one adds nothing.
    assert minimise([cube(1, 2), cube(-1, 3), cube(2, 3)]) == [cube(1, 2), cube(-1, 3)]


def test_a_formula_that_always_holds_is_the_empty_cube() -> None:
    assert minimise([cube(1), cube(-1)]) == [()]
    assert minimise([()]) == [()]
    assert minimise([cube(1, 2), cube(1, -2), cube(-1, 2), cube(-1, -2)]) == [()]


def test_a_formula_that_never_holds_has_no_cube() -> None:
    assert minimise([]) == []
    assert minimise([((A, True), (A, False))]) == []


def test_a_single_cube_is_kept() -> None:
    assert minimise([cube(1, -2, 3)]) == [cube(1, -2, 3)]


def test_duplicate_cubes_and_literals_count_once() -> None:
    assert minimise([cube(1, 2), cube(1, 2)]) == [cube(1, 2)]
    assert minimise([((A, True), (A, True), (B, False))]) == [cube(1, -2)]


def test_a_chain_of_fallback_checks_becomes_a_plain_or() -> None:
    # "c0, or else c1, or else c2..." is "c0 or c1 or c2...".
    count = 40
    chain = [(*((i, False) for i in range(n)), (n, True)) for n in range(count)]

    assert minimise(chain) == [((n, True),) for n in range(count)]


def test_the_result_is_in_a_stable_order_positive_first() -> None:
    cubes = [cube(-1, 3), cube(1, 2)]

    assert minimise(cubes) == minimise(reversed(cubes)) == [cube(1, 2), cube(-1, 3)]


def test_variables_lists_what_the_cubes_mention() -> None:
    assert variables([cube(1, -3), cube(4)]) == {A, C, D}
    assert variables([()]) == set()


_LITERALS = st.tuples(st.integers(0, 4), st.booleans())
_CUBES = st.lists(_LITERALS, max_size=4).map(lambda lits: tuple(sorted(dict(lits).items())))
_FORMULAS = st.lists(_CUBES, max_size=8)


@settings(max_examples=500, deadline=None)
@given(cubes=_FORMULAS)
def test_minimise_keeps_the_truth_table_and_leaves_nothing_to_drop(cubes: list[Cube]) -> None:
    result = minimise(cubes)
    expected = table(cubes, 5)

    assert table(result, 5) == expected
    assert len(set(result)) == len(result)
    for index, kept in enumerate(result):
        # Irredundant: without this cube, an accepted assignment is lost.
        assert table(result[:index] + result[index + 1 :], 5) != expected
        # Prime: without any one literal, a rejected assignment is accepted.
        for literal in kept:
            wider = tuple(lit for lit in kept if lit != literal)
            assert any(
                holds([wider], values) and not holds(cubes, values)
                for values in product([False, True], repeat=5)
            )
