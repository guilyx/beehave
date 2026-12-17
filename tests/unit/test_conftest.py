"""``tests/conftest.py``: the Hypothesis profiles and ``--fail-on-skip``."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from hypothesis import settings

from tests.conftest import (
    DEFAULT_PROFILE,
    EXAMPLE_SCALE,
    EXAMPLE_TIMEOUT,
    PROFILE_VARIABLE,
    TIMEOUT_VARIABLE,
    scaled_examples,
)
from tests.helpers import ROOT

if TYPE_CHECKING:
    from pathlib import Path

# A property test that records what it drew, asking for 200 examples.
_PROBE = """
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

DRAWN = Path(__file__).with_name("drawn.txt")


@settings(max_examples=200, deadline=None)
@given(value=st.integers())
def test_probe(value: int) -> None:
    with DRAWN.open("a") as out:
        out.write(f"{value}\\n")
"""


def _pytest(
    tmp_path: Path, test: str, *args: str, profile: str | None = None, timeout: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run one test file in a scratch project that uses this repository's conftest."""
    tests = tmp_path / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "__init__.py").write_text("", encoding="utf-8")
    conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    (tests / "conftest.py").write_text(conftest, encoding="utf-8")
    (tests / "test_probe.py").write_text(test, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in {PROFILE_VARIABLE, TIMEOUT_VARIABLE}}
    if profile is not None:
        env[PROFILE_VARIABLE] = profile
    if timeout is not None:
        env[TIMEOUT_VARIABLE] = timeout
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests", *args],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def _draws(tmp_path: Path, profile: str | None) -> list[str]:
    """Run the probe under ``profile``; return what it drew."""
    drawn = tmp_path / "tests" / "drawn.txt"
    drawn.unlink(missing_ok=True)
    result = _pytest(tmp_path, _PROBE, profile=profile)
    assert result.returncode == 0, result.stdout + result.stderr
    return drawn.read_text().splitlines()


def test_the_three_profiles_are_registered() -> None:
    assert set(EXAMPLE_SCALE) == {"ci", "dev", "nightly"}
    assert settings.get_profile("ci").derandomize
    assert settings.get_profile("ci").database is None
    assert settings.get_profile("dev").derandomize
    assert not settings.get_profile("nightly").derandomize
    assert EXAMPLE_SCALE["dev"] < EXAMPLE_SCALE["ci"] == 1.0 < EXAMPLE_SCALE["nightly"]


def test_the_default_profile_is_the_one_ci_runs() -> None:
    assert DEFAULT_PROFILE == "ci"


@pytest.mark.parametrize(
    ("count", "scale", "expected"),
    [(1200, 1.0, 1200), (1200, 0.1, 120), (200, 5.0, 1000), (50, 0.1, 10), (5, 0.1, 5)],
)
def test_example_counts_scale_down_to_a_floor(count: int, scale: float, expected: int) -> None:
    assert scaled_examples(count, scale) == expected


def test_the_ci_profile_draws_the_same_examples_every_run(tmp_path: Path) -> None:
    first = _draws(tmp_path, "ci")
    second = _draws(tmp_path, "ci")

    assert len(first) == 200
    assert first == second
    assert _draws(tmp_path, None) == first  # and it is the default


def test_the_dev_profile_runs_a_tenth_of_the_examples(tmp_path: Path) -> None:
    draws = _draws(tmp_path, "dev")

    assert len(draws) == 20
    assert draws == _draws(tmp_path, "dev")


def test_the_nightly_profile_runs_more_examples(tmp_path: Path) -> None:
    # Random draws: a repeated value may not be run twice, so no exact count.
    assert len(_draws(tmp_path, "nightly")) > 200


# ------------------------------------------------- an example that hangs ---

# Ends at once for small numbers, and never for the others.
_HANGS = """
from hypothesis import given, settings
from hypothesis import strategies as st


@settings(max_examples=50, deadline=None)
@given(value=st.integers(min_value=0, max_value=1000))
def test_probe(value: int) -> None:
    while value >= 3:
        pass
"""

needs_alarm = pytest.mark.skipif(not hasattr(signal, "SIGALRM"), reason="no SIGALRM here")


def test_only_the_nightly_profile_limits_how_long_an_example_runs() -> None:
    assert set(EXAMPLE_TIMEOUT) == {"nightly"}


@needs_alarm
def test_an_example_that_never_ends_is_reported_with_the_value_that_caused_it(
    tmp_path: Path,
) -> None:
    result = _pytest(tmp_path, _HANGS, profile="ci", timeout="0.2")

    assert result.returncode == 1
    assert "TimeoutError: this example ran for more than 0.2 s" in result.stdout
    # Hypothesis names the example, shrunk to the smallest number that hangs.
    assert "test_probe(\n" in result.stdout
    assert "value=3," in result.stdout
    assert "reproduce_failure" in result.stdout


@needs_alarm
def test_the_limit_leaves_a_test_that_ends_alone(tmp_path: Path) -> None:
    result = _pytest(tmp_path, _PROBE, profile="ci", timeout="30")

    assert result.returncode == 0, result.stdout + result.stderr


# ------------------------------------------------------------ fail on skip ---

_SKIPS = """
import pytest


def test_runs() -> None:
    assert True


def test_needs_a_tool() -> None:
    pytest.importorskip("a_module_nobody_has")
"""


def test_a_skipped_test_passes_by_default(tmp_path: Path) -> None:
    assert _pytest(tmp_path, _SKIPS).returncode == 0


def test_a_skipped_test_fails_the_run_when_asked(tmp_path: Path) -> None:
    result = _pytest(tmp_path, _SKIPS, "--fail-on-skip")

    assert result.returncode == 1
    assert "--fail-on-skip: 1 skipped" in result.stdout


def test_a_run_without_skips_passes_when_asked(tmp_path: Path) -> None:
    result = _pytest(tmp_path, "def test_runs() -> None:\n    assert True\n", "--fail-on-skip")

    assert result.returncode == 0, result.stdout + result.stderr
