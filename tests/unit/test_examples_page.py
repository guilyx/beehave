"""``docs/guide/examples.md`` is ``examples/README.md`` with its links rewritten."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
FIX = "edit examples/README.md, then run `python3 scripts/sync_examples_page.py`"


def _load_sync_script() -> ModuleType:
    path = ROOT / "scripts" / "sync_examples_page.py"
    spec = importlib.util.spec_from_file_location("sync_examples_page", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SYNC = _load_sync_script()


def test_the_docs_page_is_what_the_readme_gives() -> None:
    readme = (ROOT / "examples" / "README.md").read_text(encoding="utf-8")
    page = (ROOT / "docs" / "guide" / "examples.md").read_text(encoding="utf-8")

    assert page == SYNC.guide_page(readme), f"docs/guide/examples.md is stale; {FIX}"


def test_check_passes_on_the_repository(capsys: pytest.CaptureFixture[str]) -> None:
    assert SYNC.main(["--check"]) == 0
    assert capsys.readouterr().out == ""


def test_the_page_says_where_the_trees_are_right_after_the_title() -> None:
    page = SYNC.guide_page("# Examples\n\nThree small trees.\n")

    assert page == (
        "# Examples\n\n"
        "The trees live in the [`examples/`](https://github.com/guilyx/beehave/tree/main/examples)\n"
        "folder of the repository.\n\n"
        "Three small trees.\n"
    )


@pytest.mark.parametrize(
    ("readme", "page"),
    [
        # A file of examples/ is linked on GitHub.
        (
            "[x](aerial/a.xml)",
            "[x](https://github.com/guilyx/beehave/blob/main/examples/aerial/a.xml)",
        ),
        # A page of the published docs is linked by its source, so the build checks it.
        ("[lint](https://guilyx.github.io/beehave/guide/lint/)", "[lint](lint.md)"),
        (
            "[labels](https://guilyx.github.io/beehave/guide/configuration/#operator-labels)",
            "[labels](configuration.md#operator-labels)",
        ),
        # Left alone: an anchor of the page, and any other address.
        ("[below](#every-example-in-three-formats)", "[below](#every-example-in-three-formats)"),
        (
            "[config](https://github.com/guilyx/beehave/blob/main/examples/beehave.yaml)",
            "[config](https://github.com/guilyx/beehave/blob/main/examples/beehave.yaml)",
        ),
        ("[site](https://guilyx.github.io/beehave/)", "[site](https://guilyx.github.io/beehave/)"),
    ],
)
def test_links_are_rewritten_for_the_site(readme: str, page: str) -> None:
    assert SYNC.guide_page(f"# T\n\nSee {readme}.\n").endswith(f"See {page}.\n")


def test_code_blocks_are_left_as_they_are() -> None:
    block = '```mermaid\n    a1["Land"](aerial/x.xml)\n```\n'

    assert SYNC.guide_page(f"# T\n\n{block}").endswith(block)


def test_a_stale_page_is_detected(tmp_path: Path) -> None:
    source = tmp_path / "README.md"
    target = tmp_path / "examples.md"
    source.write_text("# T\n\n[x](a.xml)\n", encoding="utf-8")

    assert SYNC.is_stale(source, target)  # missing
    target.write_text(SYNC.guide_page(source.read_text(encoding="utf-8")), encoding="utf-8")
    assert not SYNC.is_stale(source, target)
    source.write_text("# T\n\n[x](b.xml)\n", encoding="utf-8")
    assert SYNC.is_stale(source, target)
