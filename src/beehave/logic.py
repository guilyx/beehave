"""Two-level minimisation of boolean formulas, with the standard library only.

A formula is a disjunction of *cubes*; a cube is a conjunction of literals over
numbered variables. :func:`minimise` returns an equivalent disjunction in which

- every cube is a **prime implicant**: dropping any of its literals would make
  it cover an assignment the formula rejects;
- no cube is **redundant**: dropping any cube would lose an assignment the
  formula accepts.

So ``(a and b) or (a and not b)`` becomes ``a``, ``a or (a and b)`` becomes
``a``, and a formula that always holds becomes the single empty cube.

The formula is first built as a reduced ordered binary decision diagram (the
variables in numeric order), then read back with the Minato-Morreale
algorithm for irredundant sums of products. Neither step enumerates the
``2**n`` assignments, so a long chain of checks stays cheap. The result is
irredundant, not always the shortest possible: finding the shortest is
NP-hard, and a deterministic answer matters more here (the graph hash covers
the guards).
"""

from __future__ import annotations

from itertools import product
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

_Atom = TypeVar("_Atom")

Cube = tuple[tuple[int, bool], ...]
"""A conjunction: ``(variable, polarity)`` pairs, sorted by variable, each
variable at most once. The empty cube always holds."""

_FALSE, _TRUE = 0, 1
_TERMINAL = 1 << 62  # the "variable" of the two terminal nodes: after every real one


class _Bdd:
    """A reduced ordered binary decision diagram store.

    A function is a node number: ``0`` is false, ``1`` is true, any other is
    ``if var then high else low``. Equal functions have equal numbers.
    """

    def __init__(self) -> None:
        self._nodes: list[tuple[int, int, int]] = [
            (_TERMINAL, _FALSE, _FALSE),
            (_TERMINAL, _TRUE, _TRUE),
        ]
        self._unique: dict[tuple[int, int, int], int] = {}
        self._ite: dict[tuple[int, int, int], int] = {}
        self._isop: dict[tuple[int, int], tuple[tuple[Cube, ...], int]] = {}

    def _node(self, var: int, low: int, high: int) -> int:
        if low == high:
            return low
        key = (var, low, high)
        known = self._unique.get(key)
        if known is None:
            known = self._unique[key] = len(self._nodes)
            self._nodes.append(key)
        return known

    def _cofactors(self, function: int, var: int) -> tuple[int, int]:
        top, low, high = self._nodes[function]
        return (low, high) if top == var else (function, function)

    def ite(self, f: int, g: int, h: int) -> int:
        """Return ``if f then g else h``."""
        if f == _TRUE:
            return g
        if f == _FALSE:
            return h
        if g == h:
            return g
        if g == _TRUE and h == _FALSE:
            return f
        key = (f, g, h)
        known = self._ite.get(key)
        if known is None:
            var = min(self._nodes[f][0], self._nodes[g][0], self._nodes[h][0])
            f0, f1 = self._cofactors(f, var)
            g0, g1 = self._cofactors(g, var)
            h0, h1 = self._cofactors(h, var)
            known = self._ite[key] = self._node(var, self.ite(f0, g0, h0), self.ite(f1, g1, h1))
        return known

    def conj(self, f: int, g: int) -> int:
        return self.ite(f, g, _FALSE)

    def disj(self, f: int, g: int) -> int:
        return self.ite(f, _TRUE, g)

    def neg(self, f: int) -> int:
        return self.ite(f, _FALSE, _TRUE)

    def cube(self, cube: Cube) -> int:
        """Return the function of one cube. A cube that needs a variable both ways is false."""
        function = _TRUE
        for var, positive in sorted(set(cube), reverse=True):
            if self._nodes[function][0] == var:
                return _FALSE
            function = (
                self._node(var, _FALSE, function) if positive else self._node(var, function, _FALSE)
            )
        return function

    def isop(self, lower: int, upper: int) -> tuple[tuple[Cube, ...], int]:
        """Return an irredundant cover ``c`` with ``lower <= c <= upper``, and its function.

        This is the Minato-Morreale recursion: split on the top variable, cover
        first what only cubes with ``not var`` can cover, then what only cubes
        with ``var`` can, then what is left with cubes that do not mention it.
        """
        if lower == _FALSE:
            return (), _FALSE
        if upper == _TRUE:
            return ((),), _TRUE
        key = (lower, upper)
        known = self._isop.get(key)
        if known is not None:
            return known
        var = min(self._nodes[lower][0], self._nodes[upper][0])
        lower0, lower1 = self._cofactors(lower, var)
        upper0, upper1 = self._cofactors(upper, var)
        cubes0, cover0 = self.isop(self.conj(lower0, self.neg(upper1)), upper0)
        cubes1, cover1 = self.isop(self.conj(lower1, self.neg(upper0)), upper1)
        rest = self.disj(
            self.conj(lower0, self.neg(cover0)),
            self.conj(lower1, self.neg(cover1)),
        )
        cubes, cover = self.isop(rest, self.conj(upper0, upper1))
        result = (
            (
                *(((var, False), *cube) for cube in cubes0),
                *(((var, True), *cube) for cube in cubes1),
                *cubes,
            ),
            self.disj(self._node(var, cover0, cover1), cover),
        )
        self._isop[key] = result
        return result


def minimise(cubes: Iterable[Cube]) -> list[Cube]:
    """Return an irredundant disjunction of prime implicants equal to ``cubes``.

    Args:
        cubes: The disjunction to minimise. A cube that asks for a variable
            both ways never holds and is ignored.

    Returns:
        The cubes of the result, each sorted by variable, in a stable order:
        by their variables, and for one variable the positive literal first.
        ``[]`` when the formula never holds, ``[()]`` when it always does.
    """
    bdd = _Bdd()
    function = _FALSE
    for cube in cubes:
        function = bdd.disj(function, bdd.cube(cube))
    cover, _ = bdd.isop(function, function)
    return sorted(cover, key=_order)


def variables(cubes: Iterable[Cube]) -> set[int]:
    """Return the variables a disjunction of cubes mentions."""
    return {var for cube in cubes for var, _ in cube}


def holds(cubes: Iterable[Cube], values: Sequence[bool]) -> bool:
    """Whether a disjunction of cubes holds when variable ``i`` has the value ``values[i]``."""
    return any(all(values[var] == positive for var, positive in cube) for cube in cubes)


def assignments(atoms: Sequence[_Atom]) -> Iterator[dict[_Atom, bool]]:
    """Yield every way to answer ``atoms``: ``2 ** len(atoms)`` mappings, all false first.

    For checking a formula against its truth table. :func:`minimise` never
    does this, so it stays cheap on many atoms; this does not.
    """
    for values in product((False, True), repeat=len(atoms)):
        yield dict(zip(atoms, values, strict=True))


def _order(cube: Cube) -> tuple[tuple[int, bool], ...]:
    return tuple((var, not positive) for var, positive in cube)


__all__ = ["Cube", "assignments", "holds", "minimise", "variables"]
