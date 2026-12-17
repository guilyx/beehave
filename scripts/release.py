"""Work out the next release from the commits on ``main`` and prepare its changelog.

The release workflow runs this on every push to ``main``. It reads the
Conventional Commits made since the last ``vX.Y.Z`` tag and picks the bump:

- a breaking change (``feat!:``, ``fix(scope)!:`` or a ``BREAKING CHANGE:``
  footer) bumps the major version, or the minor version while we are at 0.x;
- ``feat`` bumps the minor version;
- ``fix`` and ``perf`` bump the patch version;
- anything else (``docs``, ``test``, ``ci``, ``chore``, ``refactor``, ...) does
  not release.

A commit only counts if it changes what ships: a file under ``src/``, or the
tables of ``pyproject.toml`` that describe the package (``[project]``,
``[build-system]``, ``[tool.uv.build-backend]``; not the dependency groups or
the settings of the tools). The type and the scope are what the author wrote;
the files are what happened. So ``feat(experiments):`` or a ``fix:`` to the
docs, the tests, the workflows or this script never cuts a release of a
package that did not change.

A release with a breaking change must say so in the changelog: dating the
``## [Unreleased]`` section fails unless it has a ``### Changed`` or a
``### Removed`` heading.

With no release tag yet, the first release is the version in ``pyproject.toml``
without its pre-release or dev suffix (``0.1.0.dev0`` gives ``0.1.0``).

Usage::

    python3 scripts/release.py next                # print the next version, or nothing
    python3 scripts/release.py check               # can the changelog be released as it is?
    python3 scripts/release.py changelog 0.2.0     # date the Unreleased section as 0.2.0
    python3 scripts/release.py citation 0.2.0      # set the version and the day in CITATION.cff
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_URL = "https://github.com/guilyx/beehave"

_HEADER = re.compile(r"^(?P<type>[A-Za-z]+)(?:\([^)]*\))?(?P<bang>!)?: (?P<subject>.+)$")
_BREAKING_FOOTER = re.compile(r"^BREAKING[ -]CHANGE: ", re.MULTILINE)
_RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
_PYPROJECT_VERSION = re.compile(r'^version = "(\d+)\.(\d+)\.(\d+)[^"]*"$', re.MULTILINE)

# What ends up in the wheel and its metadata. A commit that touches none of
# these cannot change the package, whatever its message says.
SHIPPED = ("src/", "pyproject.toml")
# In pyproject.toml, the tables that describe the package. The rest of the
# file (dependency groups, pytest, ruff, mypy, coverage) is for development.
PACKAGING_TABLES = ("project", "build-system", "tool.uv.build-backend")
_TABLE = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(?:#.*)?$")


class Bump(IntEnum):
    """How much a set of commits moves the version."""

    NONE = 0
    PATCH = 1
    MINOR = 2
    MAJOR = 3


@dataclass(frozen=True)
class Commit:
    """One Conventional Commit, reduced to what the release needs."""

    type: str
    subject: str
    breaking: bool
    header: str = ""
    ships: bool = True
    """Whether the commit changes a file that ships (see ``SHIPPED``)."""

    @property
    def releasing(self) -> bool:
        """Whether the message asks for a release, wherever the changes are."""
        return self.breaking or self.type in {"feat", "fix", "perf"}

    @property
    def bump(self) -> Bump:
        """The bump this commit asks for on its own."""
        if not self.ships:
            return Bump.NONE
        if self.breaking:
            return Bump.MAJOR
        if self.type == "feat":
            return Bump.MINOR
        if self.type in {"fix", "perf"}:
            return Bump.PATCH
        return Bump.NONE


Version = tuple[int, int, int]


def ships(path: str) -> bool:
    """Whether a path of the repository is part of what is published."""
    return any(
        path == entry or (entry.endswith("/") and path.startswith(entry)) for entry in SHIPPED
    )


def packaging(pyproject: str) -> str:
    """The lines of a ``pyproject.toml`` that describe the package: see ``PACKAGING_TABLES``."""
    kept = []
    keep = False
    for line in pyproject.splitlines():
        table = _TABLE.match(line)
        if table:
            name = table[1]
            keep = any(name == t or name.startswith(f"{t}.") for t in PACKAGING_TABLES)
        if keep:
            kept.append(line.rstrip())
    return "\n".join(kept)


def parse_commit(message: str, paths: list[str] | None = None) -> Commit | None:
    """Read a commit message; ``None`` when its first line is not a Conventional Commit.

    ``paths`` are the files the commit changes. Without them (a message on its
    own) the commit is taken to ship.
    """
    header, _, body = message.strip().partition("\n")
    match = _HEADER.match(header.strip())
    if match is None:
        return None
    return Commit(
        type=match["type"].lower(),
        subject=match["subject"].strip(),
        breaking=bool(match["bang"]) or bool(_BREAKING_FOOTER.search(body)),
        header=header.strip(),
        ships=paths is None or any(ships(path) for path in paths),
    )


def bump_of(commits: list[Commit]) -> Bump:
    """The largest bump asked for by any of the commits."""
    return max((c.bump for c in commits), default=Bump.NONE)


def next_version(current: Version, bump: Bump) -> Version:
    """Apply a bump. While the major version is 0, breaking changes bump the minor."""
    major, minor, patch = current
    if bump is Bump.MAJOR and major == 0:
        bump = Bump.MINOR
    if bump is Bump.MAJOR:
        return (major + 1, 0, 0)
    if bump is Bump.MINOR:
        return (major, minor + 1, 0)
    if bump is Bump.PATCH:
        return (major, minor, patch + 1)
    return current


def format_version(version: Version) -> str:
    """``(0, 2, 0)`` as ``0.2.0``."""
    return ".".join(str(part) for part in version)


# --------------------------------------------------------------------- git ---


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout


def _file_at(revision: str, path: str, cwd: Path) -> str:
    """A file as it was at a revision; empty when the revision or the file does not exist."""
    result = subprocess.run(  # noqa: S603
        ["git", "show", f"{revision}:{path}"],  # noqa: S607
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout if result.returncode == 0 else ""


def last_release(cwd: Path) -> tuple[str, Version] | None:
    """The highest ``vX.Y.Z`` tag reachable from HEAD, if any. Pre-release tags are ignored."""
    found: list[tuple[Version, str]] = []
    for tag in _git("tag", "--merged", "HEAD", "--list", "v*", cwd=cwd).split():
        match = _RELEASE_TAG.match(tag)
        if match:
            found.append(((int(match[1]), int(match[2]), int(match[3])), tag))
    if not found:
        return None
    version, tag = max(found)
    return tag, version


def commits_since(tag: str | None, cwd: Path) -> list[Commit]:
    """The Conventional Commits after ``tag`` (all of them without a tag), merges left out."""
    revision = f"{tag}..HEAD" if tag else "HEAD"
    found = []
    for sha in _git("rev-list", "--no-merges", revision, cwd=cwd).split():
        message = _git("show", "--no-patch", "--format=%B", sha, cwd=cwd)
        # Without rename detection a file moved out of the package still shows
        # its old path. NUL-separated, so no file name can be misread.
        changed = _git(
            "diff-tree",
            "--root",
            "--no-commit-id",
            "--name-only",
            "--no-renames",
            "-r",
            "-z",
            sha,
            cwd=cwd,
        )
        paths = [path for path in changed.split("\0") if path]
        if "pyproject.toml" in paths and packaging(
            _file_at(f"{sha}^", "pyproject.toml", cwd)
        ) == packaging(_file_at(sha, "pyproject.toml", cwd)):
            paths.remove("pyproject.toml")  # only the settings of the tools changed
        commit = parse_commit(message, paths)
        if commit is not None:
            found.append(commit)
    return found


def pyproject_version(cwd: Path) -> Version:
    """The release part of the version in ``pyproject.toml``."""
    match = _PYPROJECT_VERSION.search((cwd / "pyproject.toml").read_text(encoding="utf-8"))
    if match is None:
        msg = 'pyproject.toml has no `version = "X.Y.Z..."` line'
        raise ValueError(msg)
    return (int(match[1]), int(match[2]), int(match[3]))


def plan(cwd: Path) -> tuple[str | None, str | None, list[Commit]]:
    """``(next version, previous tag, commits)``; the version is ``None`` when nothing releases."""
    previous = last_release(cwd)
    tag = previous[0] if previous else None
    commits = commits_since(tag, cwd)
    bump = bump_of(commits)
    if bump is Bump.NONE:
        return None, tag, commits
    if previous is None:
        return format_version(pyproject_version(cwd)), None, commits
    return format_version(next_version(previous[1], bump)), tag, commits


# --------------------------------------------------------------- changelog ---

_UNRELEASED = "## [Unreleased]"
# Where the changelog promises to put breaking changes.
_BREAKING_HEADING = re.compile(r"^### (Changed|Removed)[ \t]*$", re.MULTILINE)
_SECTIONS = (
    ("Changed", "**Breaking:** ", lambda c: c.breaking),
    ("Added", "", lambda c: not c.breaking and c.type == "feat"),
    ("Fixed", "", lambda c: not c.breaking and c.type in {"fix", "perf"}),
)


def notes_from_commits(commits: list[Commit]) -> str:
    """Release notes for when nobody wrote any under Unreleased, from the commits that ship."""
    blocks = []
    for title, prefix, keep in _SECTIONS:
        lines = [
            f"- {prefix}{c.subject[:1].upper()}{c.subject[1:]}"
            for c in commits
            if c.ships and keep(c)
        ]
        if lines:
            blocks.append(f"### {title}\n\n" + "\n".join(lines))
    return "\n\n".join(blocks)


def _check_breaking_changes_are_written_down(body: str, commits: list[Commit]) -> None:
    breaking = [c for c in commits if c.breaking and c.ships]
    if not breaking or _BREAKING_HEADING.search(body):
        return
    listed = "\n".join(f"  - {c.header or c.subject}" for c in breaking)
    msg = (
        "these commits make a breaking change, but the Unreleased section of CHANGELOG.md "
        "has no '### Changed' or '### Removed' heading:\n"
        f"{listed}\n"
        "Say under one of the two what breaks and what to do instead, then release again."
    )
    raise ValueError(msg)


def release_changelog(
    text: str,
    version: str,
    previous_tag: str | None,
    commits: list[Commit],
    date: dt.date,
) -> str:
    """Turn ``## [Unreleased]`` into ``## [version] - date`` and update the links at the end.

    A fresh, empty Unreleased section goes above the release. If the Unreleased
    section was empty, its notes are written from the commits.

    Raises:
        ValueError: there is no Unreleased section, or the commits make a
            breaking change and the section has no ``### Changed`` or
            ``### Removed`` heading.
    """
    start = text.find(_UNRELEASED)
    if start < 0:
        msg = f"CHANGELOG.md has no '{_UNRELEASED}' heading"
        raise ValueError(msg)
    body_start = start + len(_UNRELEASED)
    end_match = re.compile(r"^(## |\[[^\]]+\]: )", re.MULTILINE).search(text, body_start)
    end = end_match.start() if end_match else len(text)
    body = text[body_start:end].strip() or notes_from_commits(commits)
    _check_breaking_changes_are_written_down(body, commits)

    released = f"{_UNRELEASED}\n\n## [{version}] - {date.isoformat()}\n\n{body}\n\n"
    text = text[:start] + released + text[end:]

    compare = (
        f"{REPO_URL}/compare/{previous_tag}...v{version}"
        if previous_tag
        else f"{REPO_URL}/releases/tag/v{version}"
    )
    links = f"[Unreleased]: {REPO_URL}/compare/v{version}...HEAD\n[{version}]: {compare}"
    text, count = re.subn(r"^\[Unreleased\]: .*$", links, text, count=1, flags=re.MULTILINE)
    if count == 0:
        text = text.rstrip("\n") + "\n\n" + links
    return text.rstrip("\n") + "\n"


# ---------------------------------------------------------------- citation ---

_CITATION_FIELDS = ("version", "date-released")


def release_citation(text: str, version: str, date: dt.date) -> str:
    """Set ``version`` and ``date-released`` in the text of a ``CITATION.cff``.

    Raises:
        ValueError: one of the two fields is not there, on a line of its own.
    """
    values = {"version": version, "date-released": f'"{date.isoformat()}"'}
    for field in _CITATION_FIELDS:
        text, count = re.subn(
            rf"^{field}: .*$", f"{field}: {values[field]}", text, count=1, flags=re.MULTILINE
        )
        if count == 0:
            msg = f"CITATION.cff has no top-level '{field}:' line"
            raise ValueError(msg)
    return text


# --------------------------------------------------------------------- CLI ---


def main(argv: list[str] | None = None) -> int:
    """Entry point; see the module docstring."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("next", help="print the next version, or nothing if none is due")
    commands.add_parser("check", help="check that the changelog can be released as it is")
    changelog = commands.add_parser("changelog", help="date the Unreleased section")
    changelog.add_argument("version")
    citation = commands.add_parser("citation", help="set the version and day in CITATION.cff")
    citation.add_argument("version")
    args = parser.parse_args(argv)
    today = dt.datetime.now(dt.timezone.utc).date()

    if args.command == "citation":
        path = args.root / "CITATION.cff"
        try:
            text = path.read_text(encoding="utf-8")
            path.write_text(release_citation(text, args.version, today), encoding="utf-8")
        except (OSError, ValueError) as error:
            print(f"error: CITATION.cff: {error}", file=sys.stderr)
            return 1
        return 0

    version, previous_tag, commits = plan(args.root)
    if args.command == "next":
        for commit in commits:
            if commit.releasing and not commit.ships:
                print(
                    f"not released, it changes nothing in src/ or pyproject.toml: {commit.header}",
                    file=sys.stderr,
                )
        if version:
            print(version)
        return 0
    target = version if args.command == "check" else args.version
    if target is None:  # a check when no release is due
        return 0

    path = args.root / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    try:
        released = release_changelog(text, target, previous_tag, commits, today)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.command == "changelog":
        path.write_text(released, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
