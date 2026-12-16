"""The Hypothesis profiles of ``tests/conftest.py``: what CI runs is repeatable."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from hypothesis import settings

from tests.conftest import (
    DEFAULT_PROFILE,
    EXAMPLE_SCALE,
    PROFILE_VARIABLE,
    ROOT,
    scaled_examples,
)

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


def _draws(tmp_path: Path, profile: str | None) -> list[str]:
    """Run the probe under ``profile`` with this repository's conftest; return what it drew."""
    tests = tmp_path / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "__init__.py").write_text("")
    (tests / "conftest.py").write_text((ROOT / "tests" / "conftest.py").read_text("utf-8"))
    (tests / "test_probe.py").write_text(_PROBE)
    drawn = tests / "drawn.txt"
    drawn.unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if k != PROFILE_VARIABLE}
    if profile is not None:
        env[PROFILE_VARIABLE] = profile
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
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
