"""The guard on an edge: a formula over checks."""

from __future__ import annotations

from dataclasses import replace

from beehave.graph import Condition, Edge, Guard, Literal

C = Literal(Condition("c", "C"))
D = Literal(Condition("d", "D", "D is off"))
E = Literal(Condition("e", "E"))


def test_no_guard_always_holds_and_is_falsy() -> None:
    guard = Guard()

    assert not guard
    assert str(guard) == ""
    assert guard.holds(lambda _: False)
    assert guard.literals == ()
    assert guard.conditions == ()
    assert Edge("a1", "a2", None).guard == guard


def test_one_alternative_reads_as_a_conjunction() -> None:
    guard = Guard.all_of(C, D.negate())

    assert guard
    assert guard.alternatives == ((C, D.negate()),)
    assert str(guard) == "C and D is off"
    assert Guard.all_of() == Guard()


def test_several_alternatives_read_as_an_or_of_ands() -> None:
    guard = Guard(((C,), (D, E.negate()), (D.negate(),)))

    assert str(guard) == "C or (D and not E) or D is off"


def test_a_guard_holds_when_one_alternative_holds() -> None:
    guard = Guard(((C, D), (E.negate(),)))
    values = {"c": True, "d": False, "e": True}

    assert not guard.holds(lambda condition: values[condition.key])
    assert guard.holds(lambda condition: values[condition.key] or condition.key == "d")
    assert guard.holds(lambda condition: condition.key != "e")


def test_literals_and_conditions_are_listed_once_in_order() -> None:
    guard = Guard(((C, D), (C, D.negate()), (E,)))

    assert guard.literals == (C, D, D.negate(), E)
    assert guard.conditions == (C.condition, D.condition, E.condition)


def test_an_alternative_that_asks_for_nothing_makes_the_guard_always_hold() -> None:
    assert Guard(((C,), ())) == Guard()


def test_a_check_at_another_epoch_is_another_check() -> None:
    later = Literal(replace(C.condition, epoch=1))

    assert later != C
    assert later.condition != C.condition
    assert Guard.all_of(C, later.negate()).conditions == (C.condition, later.condition)
    # The labels are the same, so one alternative writes them once.
    assert str(Guard.all_of(C, later)) == "C"
    assert str(Guard.all_of(C, later.negate())) == "C and not C"


def test_labels_and_nodes_are_not_part_of_a_check() -> None:
    assert Condition("c", "shown otherwise") == C.condition
