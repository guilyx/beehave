"""Shared test helpers, the Hypothesis profiles the suite runs under, and ``--fail-on-skip``.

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

Under ``nightly`` one example may run for two minutes at most
(``HYPOTHESIS_EXAMPLE_TIMEOUT``, in seconds, changes that). A random tree that
makes the code under test, or a test helper, loop for ever is then a failure
that Hypothesis shrinks and prints, instead of a job that is killed without a
word. The other profiles have no limit: their examples are known to end, and
a slow machine must not turn one into a failure.
"""

from __future__ import annotations

import functools
import os
import signal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hypothesis import settings

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
EXAMPLES = ROOT / "examples"

PROFILE_VARIABLE = "HYPOTHESIS_PROFILE"
DEFAULT_PROFILE = "ci"
# How each profile scales the number of examples a test asks for.
EXAMPLE_SCALE = {"ci": 1.0, "dev": 0.1, "nightly": 5.0}
_MIN_EXAMPLES = 10
TIMEOUT_VARIABLE = "HYPOTHESIS_EXAMPLE_TIMEOUT"
# Seconds one example may run for, per profile; no entry, no limit.
EXAMPLE_TIMEOUT = {"nightly": 120.0}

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


def current_timeout() -> float | None:
    """Seconds one example may run for, or ``None``: the variable, else the profile's."""
    if os.environ.get(TIMEOUT_VARIABLE):
        return float(os.environ[TIMEOUT_VARIABLE])
    for name, seconds in EXAMPLE_TIMEOUT.items():
        if settings.default is settings.get_profile(name):
            return seconds
    return None


def time_limited(test: Callable[..., Any], seconds: float) -> Callable[..., Any]:
    """Wrap the body of a property test so that one example fails after ``seconds``."""

    def expired(signum: int, frame: object) -> None:
        msg = f"this example ran for more than {seconds:g} s"
        raise TimeoutError(msg)

    @functools.wraps(test)
    def limited(*args: Any, **kwargs: Any) -> Any:
        previous = signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        try:
            return test(*args, **kwargs)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    return limited


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Scale each property test's ``max_examples`` by the profile in use, and limit its examples."""
    scale = current_scale()
    timeout = current_timeout() if hasattr(signal, "SIGALRM") else None  # not on Windows
    if scale == 1.0 and timeout is None:
        return
    seen: set[int] = set()
    for item in items:
        bound: Any = getattr(item, "obj", None)
        test: Any = getattr(bound, "__func__", bound)
        if not hasattr(test, "hypothesis") or id(test) in seen:
            continue
        seen.add(id(test))  # a parametrised test is collected once per parameter
        if timeout is not None:
            # The documented hook for wrapping what runs once per example.
            test.hypothesis.inner_test = time_limited(test.hypothesis.inner_test, timeout)
        if scale == 1.0:
            continue
        # Hypothesis keeps a test's settings here and reads them on each call.
        # There is no public way to change them after `@settings`; the profile
        # tests in tests/unit/test_conftest.py fail if this moves.
        own: settings = test._hypothesis_internal_use_settings
        test._hypothesis_internal_use_settings = settings(
            own, max_examples=scaled_examples(own.max_examples, scale)
        )


def pytest_addoption(parser: pytest.Parser) -> None:
    """``--fail-on-skip``: for the CI jobs whose tests skip when a tool is missing."""
    parser.addoption(
        "--fail-on-skip",
        action="store_true",
        help="fail the run if any test was skipped (a missing browser must not pass in CI)",
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Turn a green run with skipped tests into a failure under ``--fail-on-skip``."""
    if not session.config.getoption("--fail-on-skip") or exitstatus != 0:
        return
    reporter: Any = session.config.pluginmanager.get_plugin("terminalreporter")
    skipped = len(reporter.stats.get("skipped", ())) if reporter is not None else 0
    if skipped:
        reporter.write_line(f"--fail-on-skip: {skipped} skipped, see the reasons above", red=True)
        session.exitstatus = 1


def tree_xml(body: str, *, main: str | None = "Main", extra: str = "") -> str:
    """Wrap a single tree body in a BT.CPP v3 document."""
    main_attr = f' main_tree_to_execute="{main}"' if main else ""
    return f'<root{main_attr}><BehaviorTree ID="Main">{body}</BehaviorTree>{extra}</root>'
