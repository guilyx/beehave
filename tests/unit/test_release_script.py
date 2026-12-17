"""``scripts/release.py``: the next version from Conventional Commits, and the changelog."""

from __future__ import annotations

import datetime as dt
import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    path = ROOT / "scripts" / "release.py"
    spec = importlib.util.spec_from_file_location("beehave_release_script", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


REL: Any = _load()


# ------------------------------------------------------------ commit rules ---


@pytest.mark.parametrize(
    ("message", "bump"),
    [
        ("feat: read v4 trees", "MINOR"),
        ("feat(cli): a diff command", "MINOR"),
        ("fix: portable paths", "PATCH"),
        ("perf(walk): cache subtrees", "PATCH"),
        ("docs: a guide", "NONE"),
        ("chore(release): 0.1.0", "NONE"),
        ("refactor!: rename the API", "MAJOR"),
        ("feat(api)!: drop analyze()", "MAJOR"),
        ("fix: x\n\nBREAKING CHANGE: the JSON schema changed", "MAJOR"),
        ("fix: x\n\nBREAKING-CHANGE: the JSON schema changed", "MAJOR"),
    ],
)
def test_each_commit_type_asks_for_its_bump(message: str, bump: str) -> None:
    commit = REL.parse_commit(message)

    assert commit is not None
    assert commit.bump is REL.Bump[bump]


@pytest.mark.parametrize(
    "message", ["Merge pull request #13 from x/y", "Update README.md", "feat:no space"]
)
def test_other_messages_are_not_conventional_commits(message: str) -> None:
    assert REL.parse_commit(message) is None


def test_the_largest_bump_wins() -> None:
    commits = [REL.parse_commit(m) for m in ("docs: a", "fix: b", "feat: c", "test: d")]

    assert REL.bump_of(commits) is REL.Bump.MINOR
    assert REL.bump_of([]) is REL.Bump.NONE


@pytest.mark.parametrize(
    ("current", "bump", "expected"),
    [
        ((1, 2, 3), "MAJOR", (2, 0, 0)),
        ((1, 2, 3), "MINOR", (1, 3, 0)),
        ((1, 2, 3), "PATCH", (1, 2, 4)),
        ((1, 2, 3), "NONE", (1, 2, 3)),
        # While at 0.x, a breaking change is a minor release.
        ((0, 4, 1), "MAJOR", (0, 5, 0)),
    ],
)
def test_next_version(current: tuple[int, int, int], bump: str, expected: tuple[int, ...]) -> None:
    assert REL.next_version(current, REL.Bump[bump]) == expected


# ------------------------------------------------------------- git history ---


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _commit(repo: Path, message: str, path: str = "src/beehave/walk.py") -> None:
    """Commit a change to ``path``: by default a file that ships in the package."""
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as out:
        out.write(f"{message}\n")
    _git(repo, "add", "--all")
    _git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0.dev0"\n')
    _git(tmp_path, "add", ".")
    _commit(tmp_path, "chore: start")
    return tmp_path


def test_without_a_tag_the_first_release_is_the_pyproject_version(repo: Path) -> None:
    _commit(repo, "feat: something")

    version, previous, commits = REL.plan(repo)

    assert version == "0.1.0"
    assert previous is None
    assert [c.subject for c in commits] == ["something", "start"]


def test_only_commits_after_the_last_release_count(repo: Path) -> None:
    _commit(repo, "feat!: big change")
    _git(repo, "tag", "v0.1.0")
    _git(repo, "tag", "v0.2.0rc1")  # pre-releases are not a base
    _commit(repo, "docs: words")
    _commit(repo, "fix: a bug\n\nWith a body.")

    version, previous, commits = REL.plan(repo)

    assert version == "0.1.1"
    assert previous == "v0.1.0"
    assert [c.subject for c in commits] == ["a bug", "words"]


def test_nothing_releases_without_a_feat_or_a_fix(repo: Path) -> None:
    _git(repo, "tag", "v1.0.0")
    _commit(repo, "ci: faster")
    _commit(repo, "docs: typo")

    assert REL.plan(repo)[0] is None


def test_the_cli_prints_the_version_or_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert REL.main(["--root", str(repo), "next"]) == 0
    assert capsys.readouterr().out == ""

    _commit(repo, "fix: one")
    assert REL.main(["--root", str(repo), "next"]) == 0
    assert capsys.readouterr().out == "0.1.0\n"


# ------------------------------------------- only what ships can release ---


@pytest.mark.parametrize(
    ("message", "path"),
    [
        ("feat(experiments): an LTL spike", "experiments/ltl/model.py"),
        ("fix(experiments): the spike's encoding", "experiments/ltl/model.py"),
        ("feat: a guide to the viewer", "docs/guide/viewer.md"),
        ("fix(ci): the matrix", ".github/workflows/ci.yml"),
        ("perf(tests): faster strategies", "tests/property/test_walk.py"),
        ("fix(release): the changelog links", "scripts/release.py"),
        ("fix: a typo in the README", "README.md"),
        ("feat!: reorganise the examples", "examples/README.md"),
        ("fix: lock a newer ruff", "uv.lock"),
        # Not under src/, whatever the name says.
        ("fix: a helper", "tests/src/helper.py"),
        ("fix: a note", "pyproject.toml.md"),
    ],
)
def test_a_commit_that_changes_nothing_in_the_package_does_not_release(
    repo: Path, message: str, path: str
) -> None:
    _git(repo, "tag", "v0.5.0")
    _commit(repo, message, path)

    version, _, commits = REL.plan(repo)

    assert version is None
    assert [c.ships for c in commits] == [False]


@pytest.mark.parametrize(
    ("message", "path", "expected"),
    [
        ("feat(cli): a diff command", "src/beehave/cli.py", "0.6.0"),
        ("fix: read the viewer as package data", "src/beehave/viewer/viewer.js", "0.5.1"),
        ("fix: need PyYAML 6", "pyproject.toml", "0.5.1"),
        # The scope is not what decides: the files are.
        ("fix(docs): the docstring of analyze()", "src/beehave/api.py", "0.5.1"),
        ("feat(experiments): export what the spike needs", "src/beehave/graph.py", "0.6.0"),
    ],
)
def test_a_commit_that_changes_the_package_releases(
    repo: Path, message: str, path: str, expected: str
) -> None:
    _git(repo, "tag", "v0.5.0")
    _commit(repo, message, path)

    assert REL.plan(repo)[0] == expected


_PYPROJECT = """\
[build-system]
requires = ["uv_build>=0.11,<0.14"]

[project]
name = "beehave-bt"
version = "0.5.0"
dependencies = ["PyYAML>=6.0"]

[project.scripts]
beehave = "beehave.cli:main"

[dependency-groups]
test = ["pytest>=8.3"]

[tool.uv.build-backend]
module-name = "beehave"

[tool.mypy]
files = ["src", "tests"]
"""


def _edit_pyproject(repo: Path, old: str, new: str, message: str) -> None:
    path = repo / "pyproject.toml"
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    _git(repo, "commit", "-q", "--all", "-m", message)


@pytest.fixture
def packaged(repo: Path) -> Path:
    (repo / "pyproject.toml").write_text(_PYPROJECT)
    _git(repo, "commit", "-q", "--all", "-m", "chore: a full pyproject")
    _git(repo, "tag", "v0.5.0")
    return repo


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('files = ["src", "tests"]', 'files = ["src", "tests", "experiments"]'),
        ('test = ["pytest>=8.3"]', 'test = ["pytest>=8.3", "jsonschema>=4.0"]'),
        ("[tool.mypy]", "[tool.ruff]\nline-length = 100\n\n[tool.mypy]"),
    ],
)
def test_the_settings_of_the_tools_in_pyproject_do_not_ship(
    packaged: Path, old: str, new: str
) -> None:
    _edit_pyproject(packaged, old, new, "feat(experiments): type-check the spike")

    version, _, commits = REL.plan(packaged)

    assert version is None
    assert [c.ships for c in commits] == [False]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('dependencies = ["PyYAML>=6.0"]', 'dependencies = ["PyYAML>=6.0.1"]'),
        ('beehave = "beehave.cli:main"', 'beehave = "beehave.cli:main"\nbh = "beehave.cli:main"'),
        ('requires = ["uv_build>=0.11,<0.14"]', 'requires = ["uv_build>=0.12,<0.14"]'),
        ('module-name = "beehave"', 'module-name = "beehave"\nsource-exclude = ["x"]'),
        (
            "[dependency-groups]",
            '[project.optional-dependencies]\nx = ["y"]\n\n[dependency-groups]',
        ),
    ],
)
def test_the_description_of_the_package_in_pyproject_ships(
    packaged: Path, old: str, new: str
) -> None:
    _edit_pyproject(packaged, old, new, "fix: what the package declares")

    assert REL.plan(packaged)[0] == "0.5.1"


def test_only_the_tables_that_describe_the_package_are_compared() -> None:
    assert REL.packaging(_PYPROJECT).splitlines() == [
        "[build-system]",
        'requires = ["uv_build>=0.11,<0.14"]',
        "",
        "[project]",
        'name = "beehave-bt"',
        'version = "0.5.0"',
        'dependencies = ["PyYAML>=6.0"]',
        "",
        "[project.scripts]",
        'beehave = "beehave.cli:main"',
        "",
        "[tool.uv.build-backend]",
        'module-name = "beehave"',
    ]
    assert REL.packaging("") == ""
    # Not fooled by a table whose name only starts the same.
    assert REL.packaging("[projects]\nx = 1\n[tool.uv.build-backends]\ny = 2\n") == ""


def test_only_the_commits_that_ship_decide_the_bump(repo: Path) -> None:
    _git(repo, "tag", "v0.5.0")
    _commit(repo, "feat(experiments): a spike", "experiments/spike.py")
    _commit(repo, "refactor: tidy the walk", "src/beehave/walk.py")
    _commit(repo, "fix(walk): an edge", "src/beehave/walk.py")

    version, _, commits = REL.plan(repo)

    # The feat ships nothing and the refactor never releases: only the fix counts.
    assert version == "0.5.1"
    assert REL.bump_of(commits) is REL.Bump.PATCH


def test_removing_or_moving_a_file_out_of_the_package_ships(repo: Path) -> None:
    _commit(repo, "chore: a module", "src/beehave/old.py")
    _git(repo, "tag", "v0.5.0")
    _git(repo, "mv", "src/beehave/old.py", "old.py")
    _git(repo, "commit", "-q", "-m", "fix: drop a module nobody imports")

    assert REL.plan(repo)[0] == "0.5.1"


def test_a_commit_message_cannot_pass_for_a_file_list(repo: Path) -> None:
    _git(repo, "tag", "v0.5.0")
    _commit(repo, "fix: docs\n\nsrc/beehave/walk.py\npyproject.toml", "docs/index.md")

    assert REL.plan(repo)[0] is None


def test_next_says_which_commits_it_left_out(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(repo, "tag", "v0.5.0")
    _commit(repo, "feat(experiments): a spike", "experiments/spike.py")

    assert REL.main(["--root", str(repo), "next"]) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "feat(experiments): a spike" in captured.err
    assert "nothing in src/ or pyproject.toml" in captured.err


# --------------------------------------------------------------- changelog ---

CHANGELOG = """\
# Changelog

Intro.

## [Unreleased]

### Added

- A thing.

## [0.1.0] - 2026-01-01

- First.

[Unreleased]: https://github.com/guilyx/beehave/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/guilyx/beehave/releases/tag/v0.1.0
"""

DAY = dt.date(2026, 11, 12)


def test_the_unreleased_section_becomes_the_release() -> None:
    out = REL.release_changelog(CHANGELOG, "0.2.0", "v0.1.0", [], DAY)

    assert out == (
        "# Changelog\n\nIntro.\n\n"
        "## [Unreleased]\n\n"
        "## [0.2.0] - 2026-11-12\n\n### Added\n\n- A thing.\n\n"
        "## [0.1.0] - 2026-01-01\n\n- First.\n\n"
        "[Unreleased]: https://github.com/guilyx/beehave/compare/v0.2.0...HEAD\n"
        "[0.2.0]: https://github.com/guilyx/beehave/compare/v0.1.0...v0.2.0\n"
        "[0.1.0]: https://github.com/guilyx/beehave/releases/tag/v0.1.0\n"
    )


def test_an_empty_unreleased_section_is_written_from_the_commits() -> None:
    text = "# Changelog\n\n## [Unreleased]\n\n[Unreleased]: https://example.com\n"
    commits = [
        REL.parse_commit(m)
        for m in ("feat: diff two trees", "fix(cli): exit code", "feat!: new schema", "docs: x")
    ]

    out = REL.release_changelog(text, "0.1.0", None, commits, DAY)

    assert out == (
        "# Changelog\n\n## [Unreleased]\n\n## [0.1.0] - 2026-11-12\n\n"
        "### Changed\n\n- **Breaking:** New schema\n\n"
        "### Added\n\n- Diff two trees\n\n"
        "### Fixed\n\n- Exit code\n\n"
        "[Unreleased]: https://github.com/guilyx/beehave/compare/v0.1.0...HEAD\n"
        "[0.1.0]: https://github.com/guilyx/beehave/releases/tag/v0.1.0\n"
    )


# ------------------------------ a breaking change is written down as one ---

_BREAKING = "feat(api)!: drop analyze()"


def _changelog(body: str) -> str:
    return f"# Changelog\n\n## [Unreleased]\n\n{body}\n\n## [0.1.0] - 2026-01-01\n\n- First.\n"


def test_a_breaking_change_needs_a_changed_or_removed_heading() -> None:
    text = _changelog("### Added\n\n- A new way to analyse.")

    with pytest.raises(ValueError, match="### Changed") as error:
        REL.release_changelog(text, "0.2.0", "v0.1.0", [REL.parse_commit(_BREAKING)], DAY)

    assert "drop analyze()" in str(error.value)  # it names the commit


@pytest.mark.parametrize("heading", ["### Changed", "### Removed"])
def test_a_breaking_change_under_changed_or_removed_is_released(heading: str) -> None:
    text = _changelog(f"### Added\n\n- A thing.\n\n{heading}\n\n- `analyze()` is gone.")

    out = REL.release_changelog(text, "0.2.0", "v0.1.0", [REL.parse_commit(_BREAKING)], DAY)

    assert f"## [0.2.0] - 2026-11-12\n\n### Added\n\n- A thing.\n\n{heading}\n" in out


def test_a_heading_in_an_older_release_does_not_count() -> None:
    text = _changelog("### Added\n\n- A thing.") + "\n### Changed\n\n- Long ago.\n"

    with pytest.raises(ValueError, match="### Changed"):
        REL.release_changelog(text, "0.2.0", "v0.1.0", [REL.parse_commit(_BREAKING)], DAY)


def test_a_similar_heading_does_not_count() -> None:
    text = _changelog("### Changed our minds\n\n- A thing.\n\n#### Removed\n\n- No.")

    with pytest.raises(ValueError, match="### Changed"):
        REL.release_changelog(text, "0.2.0", "v0.1.0", [REL.parse_commit(_BREAKING)], DAY)


def test_without_a_breaking_change_no_heading_is_asked_for() -> None:
    text = _changelog("### Added\n\n- A thing.")
    commits = [REL.parse_commit("feat: a thing"), REL.parse_commit("fix: a bug")]

    assert "## [0.2.0]" in REL.release_changelog(text, "0.2.0", "v0.1.0", commits, DAY)


def test_a_breaking_commit_that_ships_nothing_asks_for_no_heading() -> None:
    text = _changelog("### Added\n\n- A thing.")
    commits = [REL.parse_commit("docs!: reorganise the guides", ["docs/guide/cli.md"])]

    assert "## [0.2.0]" in REL.release_changelog(text, "0.2.0", "v0.1.0", commits, DAY)


def test_notes_written_from_the_commits_put_breaking_changes_under_changed() -> None:
    text = "# Changelog\n\n## [Unreleased]\n\n[Unreleased]: https://example.com\n"

    out = REL.release_changelog(text, "0.2.0", "v0.1.0", [REL.parse_commit(_BREAKING)], DAY)

    assert "### Changed\n\n- **Breaking:** Drop analyze()\n" in out


def test_the_cli_refuses_to_date_a_breaking_release_without_the_heading(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- A.\n"
    (repo / "CHANGELOG.md").write_text(before)
    _commit(repo, "feat: a\n\nBREAKING CHANGE: the JSON document has a new shape")

    assert REL.main(["--root", str(repo), "changelog", "0.1.0"]) == 1

    assert "### Changed" in capsys.readouterr().err
    assert (repo / "CHANGELOG.md").read_text() == before  # nothing half-written


def test_check_passes_or_fails_like_the_release_would(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n### Added\n\n- A.\n")
    _commit(repo, "feat: a")
    assert REL.main(["--root", str(repo), "check"]) == 0

    _commit(repo, "fix(api)!: rename a field")
    assert REL.main(["--root", str(repo), "check"]) == 1
    assert "rename a field" in capsys.readouterr().err

    with (repo / "CHANGELOG.md").open("a") as out:
        out.write("\n### Changed\n\n- **Breaking:** a field has a new name.\n")
    assert REL.main(["--root", str(repo), "check"]) == 0
    assert "## [0.1.0]" not in (repo / "CHANGELOG.md").read_text()  # a check writes nothing


def test_check_passes_when_nothing_is_due(repo: Path) -> None:
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n")
    _git(repo, "tag", "v1.0.0")
    _commit(repo, "docs: words", "docs/index.md")

    assert REL.main(["--root", str(repo), "check"]) == 0


def test_a_changelog_without_unreleased_is_refused() -> None:
    with pytest.raises(ValueError, match="Unreleased"):
        REL.release_changelog("# Changelog\n", "0.1.0", None, [], DAY)


def test_the_cli_rewrites_changelog_md(repo: Path) -> None:
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n- A.\n")
    _commit(repo, "feat: a")

    assert REL.main(["--root", str(repo), "changelog", "0.1.0"]) == 0

    text = (repo / "CHANGELOG.md").read_text()
    assert "## [0.1.0] - " in text
    assert text.endswith("[0.1.0]: https://github.com/guilyx/beehave/releases/tag/v0.1.0\n")


def test_the_real_changelog_can_be_released() -> None:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    out = REL.release_changelog(text, "0.1.0", None, [], DAY)

    assert "## [Unreleased]\n\n## [0.1.0] - 2026-11-12\n\n" in out
    assert out.count("## [Unreleased]") == 1
    assert "[Unreleased]: https://github.com/guilyx/beehave/compare/v0.1.0...HEAD\n" in out


# ------------------------------------------------------------ CITATION.cff ---

CITATION = """\
cff-version: 1.2.0
title: "Beehave"
abstract: >-
  The version: 0.0.1 of nothing, date-released: never.
license: Apache-2.0
version: 0.1.0.dev0
date-released: "2026-10-14"
keywords:
  - robotics
"""


def test_the_citation_file_gets_the_version_and_the_day() -> None:
    out = REL.release_citation(CITATION, "0.12.0", DAY)

    assert out == CITATION.replace("version: 0.1.0.dev0", "version: 0.12.0").replace(
        'date-released: "2026-10-14"', 'date-released: "2026-11-12"'
    )


@pytest.mark.parametrize("field", ["version", "date-released"])
def test_a_citation_file_without_the_field_is_refused(field: str) -> None:
    text = "\n".join(line for line in CITATION.splitlines() if not line.startswith(f"{field}:"))

    with pytest.raises(ValueError, match=field):
        REL.release_citation(text, "0.12.0", DAY)


def test_the_cli_rewrites_citation_cff(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert REL.main(["--root", str(repo), "citation", "0.12.0"]) == 1  # no file yet
    assert "CITATION.cff" in capsys.readouterr().err

    (repo / "CITATION.cff").write_text(CITATION)
    assert REL.main(["--root", str(repo), "citation", "0.12.0"]) == 0

    text = (repo / "CITATION.cff").read_text()
    assert "\nversion: 0.12.0\n" in text
    assert "0.1.0.dev0" not in text


def test_the_real_citation_file_names_the_current_release() -> None:
    """``CITATION.cff`` and ``pyproject.toml`` agree, and the release keeps it so."""
    text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    version = REL.format_version(REL.pyproject_version(ROOT))

    assert f"\nversion: {version}\n" in text
    assert REL.release_citation(text, version, DAY).count(f"version: {version}\n") == 1
    # The day of that release, as the changelog has it.
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    released = changelog.split(f"## [{version}] - ", 1)[1][:10]
    assert f'\ndate-released: "{released}"\n' in text


def test_the_release_workflow_updates_the_citation_file() -> None:
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

    assert 'scripts/release.py changelog "$VERSION"' in workflow
    assert 'scripts/release.py citation "$VERSION"' in workflow
