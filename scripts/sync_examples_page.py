"""Write the Examples page of the docs from ``examples/README.md``.

The examples are described once, in ``examples/README.md``, which GitHub shows
next to the trees. The documentation site cannot reference files outside
``docs/``, so ``docs/guide/examples.md`` is that file again with its links
rewritten:

- a link to a file of ``examples/`` becomes a link to that file on GitHub;
- a link to a page of the published docs becomes a link to the page's source,
  which the site resolves (and checks) itself;
- a sentence after the title says where the trees are.

``examples/README.md`` is the source of truth: edit it, then run this script.
``tests/unit/test_examples_page.py`` fails as soon as the page differs.

Run it from anywhere::

    python3 scripts/sync_examples_page.py          # rewrite docs/guide/examples.md
    python3 scripts/sync_examples_page.py --check  # exit 1 if it is stale
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "examples" / "README.md"
TARGET = ROOT / "docs" / "guide" / "examples.md"

REPO_URL = "https://github.com/guilyx/beehave"
GUIDE_URL = "https://guilyx.github.io/beehave/guide/"
INTRO = (
    f"The trees live in the [`examples/`]({REPO_URL}/tree/main/examples)\n"
    "folder of the repository.\n"
)

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_GUIDE_PAGE = re.compile(re.escape(GUIDE_URL) + r"([a-z0-9-]+)/?(#[^)]*)?$")
_FENCE = "```"


def _target(target: str) -> str:
    """One link target of the README, as the docs page writes it."""
    page = _GUIDE_PAGE.match(target)
    if page:
        return f"{page[1]}.md{page[2] or ''}"
    if target.startswith(("#", "mailto:")) or "://" in target:
        return target
    return f"{REPO_URL}/blob/main/examples/{target}"


def guide_page(readme: str) -> str:
    """The text of ``docs/guide/examples.md`` for a given ``examples/README.md``.

    Args:
        readme: The text of ``examples/README.md``. Its first line is the title.

    Returns:
        The page: the same text with the introduction added and the links
        rewritten. Fenced code blocks are left as they are.
    """
    title, _, body = readme.partition("\n")
    lines = []
    fenced = False
    for line in body.splitlines(keepends=True):
        if line.lstrip().startswith(_FENCE):
            fenced = not fenced
        lines.append(line if fenced else _LINK.sub(lambda m: f"]({_target(m[1])})", line))
    return f"{title}\n\n{INTRO}{''.join(lines)}"


def is_stale(source: Path = SOURCE, target: Path = TARGET) -> bool:
    """Whether the docs page is missing or differs from what the README gives."""
    return not target.is_file() or target.read_text(encoding="utf-8") != guide_page(
        source.read_text(encoding="utf-8")
    )


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Args:
        argv: Arguments without the program name; ``None`` reads ``sys.argv``.

    Returns:
        The exit status: 1 when ``--check`` finds the page stale, else 0.
    """
    parser = argparse.ArgumentParser(
        description="Write the Examples page of the docs from examples/README.md."
    )
    parser.add_argument("--check", action="store_true", help="report a stale page, write nothing")
    args = parser.parse_args(argv)
    if args.check:
        if is_stale():
            print(
                "stale: docs/guide/examples.md (source: examples/README.md); "
                "run `python3 scripts/sync_examples_page.py`"
            )
            return 1
        return 0
    if is_stale():
        TARGET.write_text(guide_page(SOURCE.read_text(encoding="utf-8")), encoding="utf-8")
        print("wrote docs/guide/examples.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
