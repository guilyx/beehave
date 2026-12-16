"""Shared test helpers, and the Hypothesis profiles the suite runs under.

Three profiles, picked with the ``HYPOTHESIS_PROFILE`` environment variable
(or pytest's ``--hypothesis-profile``):

- ``ci`` (the default, and what CI runs): every property test draws the same
  examples on every run, as many as its ``@settings`` asks for. A red run is
  then a change in the code, never a matter of luck.
- ``dev``: the same examples, a tenth of them, for a fast local run.
- ``nightly``: random examples, five times as many. The scheduled workflow
  runs it to look for new counterexamples.

The tests set their own ``max_examples``, which a profile cannot override, so
the ``dev`` and ``nightly`` profiles scale that number when the tests are
collected.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hypothesis import settings

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
EXAMPLES = ROOT / "examples"

PROFILE_VARIABLE = "HYPOTHESIS_PROFILE"
DEFAULT_PROFILE = "ci"
# How each profile scales the number of examples a test asks for.
EXAMPLE_SCALE = {"ci": 1.0, "dev": 0.1, "nightly": 5.0}
_MIN_EXAMPLES = 10

settings.register_profile("ci", derandomize=True, database=None, print_blob=True)
settings.register_profile("dev", derandomize=True, database=None, print_blob=True)
settings.register_profile("nightly", derandomize=False, print_blob=True)
settings.load_profile(os.environ.get(PROFILE_VARIABLE) or DEFAULT_PROFILE)


def scaled_examples(count: int, scale: float) -> int:
    """``count`` examples at ``scale``, never fewer than a small floor (or than ``count``)."""
    return max(round(count * scale), min(count, _MIN_EXAMPLES))


def current_scale() -> float:
    """The scale of the profile in use; 1 under a profile this file does not know."""
    for name, scale in EXAMPLE_SCALE.items():
        if settings.default is settings.get_profile(name):
            return scale
    return 1.0


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Scale each property test's ``max_examples`` by the profile in use."""
    scale = current_scale()
    if scale == 1.0:
        return
    seen: set[int] = set()
    for item in items:
        bound: Any = getattr(item, "obj", None)
        test: Any = getattr(bound, "__func__", bound)
        if not hasattr(test, "hypothesis") or id(test) in seen:
            continue
        seen.add(id(test))  # a parametrised test is collected once per parameter
        # Hypothesis keeps a test's settings here and reads them on each call.
        # There is no public way to change them after `@settings`; the profile
        # tests in tests/unit/test_hypothesis_profiles.py fail if this moves.
        own: settings = test._hypothesis_internal_use_settings
        test._hypothesis_internal_use_settings = settings(
            own, max_examples=scaled_examples(own.max_examples, scale)
        )


def tree_xml(body: str, *, main: str | None = "Main", extra: str = "") -> str:
    """Wrap a single tree body in a BT.CPP v3 document."""
    main_attr = f' main_tree_to_execute="{main}"' if main else ""
    return f'<root{main_attr}><BehaviorTree ID="Main">{body}</BehaviorTree>{extra}</root>'
