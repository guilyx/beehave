"""Random trees of the nodes the walk draws exactly, for the one-tick interpreter.

A tree is a nested tuple (``Spec``, or ``Spec4`` for BT.CPP v4 trees whose
nodes may be skipped); ``to_xml`` writes it out. There is one family of trees
per thing the interpreter knows: the plain nodes, nodes that skip, custom
nodes with a preset, bookkeeping actions and blackboard writes.
"""

from __future__ import annotations

from typing import TypeAlias

from hypothesis import strategies as st

from beehave.config import Config, config_from_dict

CONDITIONS = ("C0", "C1", "C2")
CONFIG = Config(conditions=frozenset(CONDITIONS))
Spec: TypeAlias = "tuple[str] | tuple[str, list[Spec]]"
_LEAVES = st.sampled_from(
    [
        ("Act",),
        ("Act",),
        ("Act",),
        *((c,) for c in CONDITIONS),
        ("AlwaysSuccess",),
        ("AlwaysFailure",),
    ]
)


def _extend(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    return st.one_of(
        st.tuples(
            st.sampled_from(["Sequence", "SequenceStar", "Fallback"]),
            st.lists(children, min_size=1, max_size=4),
        ),
        st.tuples(
            st.sampled_from(["Inverter", "ForceSuccess", "ForceFailure"]),
            children.map(lambda c: [c]),
        ),
        st.tuples(st.just("IfThenElse"), st.lists(children, min_size=2, max_size=3)),
    )


TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES, _extend, max_leaves=14)


def to_xml(spec: Spec) -> str:
    if len(spec) == 1:
        return f"<{spec[0]}/>"
    name, children = spec[0], spec[1]
    return f"<{name}>{''.join(to_xml(c) for c in children)}</{name}>"


SKIPS = ("k0", "k1")
Spec4: TypeAlias = "tuple[str, tuple[Spec4, ...], str | None]"
_SKIP = st.sampled_from([None, None, None, *SKIPS])
_LEAVES_V4 = st.tuples(
    st.sampled_from(["Act", "Act", "Act", *CONDITIONS, "AlwaysSuccess", "AlwaysFailure"]),
    st.just(()),
    _SKIP,
)


def _extend_v4(children: st.SearchStrategy[Spec4]) -> st.SearchStrategy[Spec4]:
    return st.one_of(
        st.tuples(
            st.sampled_from(["Sequence", "SequenceWithMemory", "Fallback"]),
            st.lists(children, min_size=1, max_size=4).map(tuple),
            _SKIP,
        ),
        st.tuples(
            st.sampled_from(["Inverter", "ForceSuccess", "ForceFailure"]),
            children.map(lambda c: (c,)),
            _SKIP,
        ),
    )


TREES_V4: st.SearchStrategy[Spec4] = st.recursive(_LEAVES_V4, _extend_v4, max_leaves=12)


def to_xml_v4(spec: Spec4) -> str:
    name, children, skip = spec
    attr = f' _skipIf="{skip}"' if skip else ""
    if not children:
        return f"<{name}{attr}/>"
    return f"<{name}{attr}>{''.join(to_xml_v4(c) for c in children)}</{name}>"


# Custom nodes the config gives a preset. The loops never end when nothing
# changes between iterations, and in these runs nothing does (every condition
# and every action keeps its value), so a loop either ends in its first pass
# or never: the interpreter reports that as "stuck". In the graph, the loop
# then leads back to an action that already ran, or has no edge to follow when
# its child runs no action. Runs where things do change between iterations
# are in test_hard_cases_match_execution.
PRESET_CONFIG = config_from_dict(
    {
        "conditions": list(CONDITIONS),
        "nodes": {
            "MySequence": "sequence",
            "MyFallback": "fallback",
            "MyChoice": "if_then_else",
            "MyInverter": "inverter",
            "KeepTrying": "until_success",
            "WaitFor": "poll_until_success",
            "RepeatUntil": {"behaves_like": "loop_until_flag", "flag_port": "until"},
            "RepeatOrFail": {"behaves_like": "loop_until_flag", "exit": "failure"},
        },
    }
)

FLAGS = ("F0", "F1")


def _extend_presets(children: st.SearchStrategy[Spec]) -> st.SearchStrategy[Spec]:
    return st.one_of(
        _extend(children),
        st.tuples(
            st.sampled_from(["MySequence", "MyFallback"]),
            st.lists(children, min_size=1, max_size=3),
        ),
        st.tuples(st.just("MyChoice"), st.lists(children, min_size=2, max_size=3)),
        st.tuples(
            st.sampled_from(
                [
                    "MyInverter",
                    "KeepTrying",
                    "WaitFor",
                    *(f"RepeatUntil until={{{f}}}" for f in FLAGS),
                    *(f"RepeatOrFail flag={{{f}}}" for f in FLAGS),
                ]
            ),
            children.map(lambda c: [c]),
        ),
    )


PRESET_TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES, _extend_presets, max_leaves=12)


def to_xml_presets(spec: Spec) -> str:
    if len(spec) == 1:
        return f"<{spec[0]}/>"
    head, children = spec[0], spec[1]
    name, _, port = head.partition(" ")
    attribute = f' {port.replace("=", "=" + chr(34))}"' if port else ""
    return f"<{name}{attribute}>{''.join(to_xml_presets(c) for c in children)}</{name}>"


# "Log" may fail and "Note" never does. Neither is a box: the graph, followed
# with the same results, must visit the other actions in the order the tree
# runs them (the run projected onto real actions), with one edge at each step.
BOOKKEEPING_CONFIG = config_from_dict(
    {
        "conditions": list(CONDITIONS),
        "bookkeeping": {"Log": {}, "Note": {"never_fails": True}},
    }
)

_LEAVES_BOOKKEEPING = st.sampled_from(
    [("Act",), ("Act",), ("Log",), ("Note",), *((c,) for c in CONDITIONS), ("AlwaysFailure",)]
)

BOOKKEEPING_TREES: st.SearchStrategy[Spec] = st.recursive(
    _LEAVES_BOOKKEEPING, _extend, max_leaves=14
)

# Blackboard writes between checks. A write may change what a condition reads,
# so in these runs every condition has one value per epoch: the number of
# writes (SetBlackboard, Log, Note) since the last action ran.
SET = "SetBlackboard output_key='k' value='1'"
_LEAVES_WRITES = st.sampled_from(
    [("Act",), ("Act",), ("Log",), ("Note",), (SET,), *((c,) for c in CONDITIONS), *[("C0",)] * 3]
)

WRITE_TREES: st.SearchStrategy[Spec] = st.recursive(_LEAVES_WRITES, _extend, max_leaves=14)
