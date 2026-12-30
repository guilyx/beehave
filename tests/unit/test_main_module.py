"""``python -m beehave`` runs the CLI; importing ``beehave.__main__`` does not."""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
import runpy
import sys

import pytest

import beehave


def test_importing_the_module_runs_nothing() -> None:
    sys.modules.pop("beehave.__main__", None)

    module = importlib.import_module("beehave.__main__")  # exited with a usage error before

    assert callable(module.main)


def test_every_module_of_the_package_can_be_imported() -> None:
    names = [m.name for m in pkgutil.walk_packages(beehave.__path__, "beehave.")]

    assert "beehave.__main__" in names
    for name in names:
        if name == "beehave.parsers.pytrees":  # needs the optional py_trees
            continue
        # The MCP SDK needs Python 3.11, so this module is only imported where it is.
        if name == "beehave.mcp" and importlib.util.find_spec("mcp") is None:
            continue
        importlib.import_module(name)


def test_running_the_module_runs_the_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["beehave", "--version"])
    sys.modules.pop("beehave.__main__", None)

    with pytest.raises(SystemExit) as exit_:
        runpy.run_module("beehave", run_name="__main__")

    assert exit_.value.code == 0
    assert capsys.readouterr().out == f"beehave {beehave.__version__}\n"
