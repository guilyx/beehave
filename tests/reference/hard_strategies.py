"""Random trees with loops, reactive nodes and parallel regions, and the worlds they run in.

For the ticking machine of :mod:`tests.reference.machine`. A tree is a nested
tuple (``Spec``); a ``World`` is everything the tree does not decide: what
each condition answers on each tick, and how long each action runs.
"""

from __future__ import annotations

from typing import Any, TypeAlias

from hypothesis import strategies as st

from beehave.config import config_from_dict
from beehave.flatten import FlatTree, flatten
from beehave.parsers import parse_string
from tests.reference.machine import World

CONDITIONS = ("C0", "C1", "C2")
CONFIG = config_from_dict(
    {
        "conditions": list(CONDITIONS),
        "nodes": {
            "KeepTrying": "until_success",
            "RepeatUntil": {"behaves_like": "loop_until_flag", "flag_port": "until"},
            "RepeatOrFail": {"behaves_like": "loop_until_flag", "exit": "failure"},
        },
    }
)

Spec: TypeAlias = "tuple[str, tuple[Spec, ...]]"
"""A tag with its attributes, and the children."""

_LEAVES: st.SearchStrategy[Spec] = st.sampled_from(
    [
        *[("Act", ())] * 4,
        *((c, ()) for c in CONDITIONS),
        ("AlwaysSuccess", ()),
        ("AlwaysFailure", ()),
    ]
)

_CONTROLS = (
    "Sequence",
    "SequenceStar",
    "Fallback",
    "ReactiveSequence",
    "ReactiveFallback",
)

_DECORATORS = (
    "Inverter",
    "ForceSuccess",
    "ForceFailure",
    *["KeepRunningUntilFailure"] * 2,
    "KeepTrying",
    *(f'RepeatUntil until="{{{c}}}"' for c in CONDITIONS[:2]),
    'RepeatOrFail flag="{C2}"',
    *(f'RetryUntilSuccessful num_attempts="{n}"' for n in (-1, 0, 1, 2, 3)),
    *(f'Repeat num_cycles="{n}"' for n in (-1, 0, 1, 2, 3)),
)


def _thresholds(children: tuple[Spec, ...]) -> st.SearchStrategy[tuple[Any, ...]]:
    count = len(children)
    return st.tuples(
        st.just(children), st.sampled_from([-1, *range(1, count + 1)]), st.integers(1, count)
    )


def _parallel(drawn: tuple[Any, ...]) -> Spec:
    children, succeed, fail = drawn
    return (f'Parallel success_threshold="{succeed}" failure_threshold="{fail}"', children)


_CHECKS: st.SearchStrategy[Spec] = st.recursive(
    st.sampled_from([(c, ()) for c in CONDITIONS]),
    lambda checks: st.one_of(
        st.tuples(st.just("Inverter"), checks.map(lambda c: (c,))),
        st.tuples(
            st.sampled_from(["Sequence", "Fallback"]),
            st.lists(checks, min_size=1, max_size=2).map(tuple),
        ),
    ),
    max_leaves=3,
)


def _reactive(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    """A reactive node the way they are written: checks first, then what runs.

    An earlier child may also be an action behind a check, the "do this
    instead when that happens" pattern.
    """
    guarded = st.one_of(
        _CHECKS,
        _CHECKS,
        st.tuples(
            st.sampled_from(["Sequence", "Fallback", "ReactiveSequence", "ReactiveFallback"]),
            st.tuples(_CHECKS, children),
        ),
    )
    return st.tuples(
        st.sampled_from(["ReactiveSequence", "ReactiveFallback"]),
        st.tuples(st.lists(guarded, min_size=1, max_size=2), children).map(
            lambda drawn: (*drawn[0], drawn[1])
        ),
    )


def _extend(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    return st.one_of(
        _reactive(children),
        _reactive(children),
        st.tuples(
            st.sampled_from(_CONTROLS), st.lists(children, min_size=1, max_size=3).map(tuple)
        ),
        st.tuples(st.sampled_from(_DECORATORS), children.map(lambda c: (c,))),
        st.tuples(st.just("IfThenElse"), st.lists(children, min_size=2, max_size=3).map(tuple)),
        st.lists(children, min_size=2, max_size=3).map(tuple).flatmap(_thresholds).map(_parallel),
    )


TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES, _extend, max_leaves=12)


def to_xml(spec: Spec) -> str:
    tag, children = spec
    if not children:
        return f"<{tag}/>"
    return f"<{tag}>{''.join(to_xml(c) for c in children)}</{tag.split()[0]}>"


def flat_tree(spec: Spec) -> FlatTree:
    xml = f'<root><BehaviorTree ID="T">{to_xml(spec)}</BehaviorTree></root>'
    return flatten(parse_string(xml, config=CONFIG))


def worlds(actions: int, loops: str) -> st.SearchStrategy[World]:
    answers = st.fixed_dictionaries(dict.fromkeys(CONDITIONS, st.booleans()))
    script = st.lists(st.tuples(st.integers(1, 3), st.booleans()), min_size=1, max_size=3)
    return st.builds(
        World,
        st.lists(answers, min_size=1, max_size=8).map(tuple),
        st.lists(script.map(tuple), min_size=actions, max_size=actions).map(tuple),
        st.just(loops),
    )


def to_xml_v4(spec: Spec) -> str:
    xml = to_xml(spec).replace("SequenceStar", "SequenceWithMemory")
    return xml.replace("success_threshold", "success_count").replace(
        "failure_threshold", "failure_count"
    )
