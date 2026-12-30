# Contributing to Beehave

Thanks for taking the time to help. Beehave turns BehaviorTree.CPP trees into
action graphs that people trust instead of reading the XML, so every
contribution is held to one standard: **a wrong arrow is worse than no
graph.** That is why we work test-first and why the review focuses on
correctness before style.

This guide covers everything from a one-line typo fix to a new node type. If
something here is unclear, that is a bug in the guide: please tell us.

- [Ways to contribute](#ways-to-contribute)
- [Reporting a tree Beehave gets wrong](#reporting-a-tree-beehave-gets-wrong)
- [Scope and the roadmap](#scope-and-the-roadmap)
- [Project layout](#project-layout)
- [Development setup](#development-setup)
- [The test-first workflow](#the-test-first-workflow)
- [Adding support for a node type](#adding-support-for-a-node-type)
- [Documentation and design decisions](#documentation-and-design-decisions)
- [Commits and pull requests](#commits-and-pull-requests)
- [Licensing of contributions](#licensing-of-contributions)
- [How releases are made](#how-releases-are-made)

Everyone taking part in the project follows our
[Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to contribute

- **Report a tree Beehave mishandles.** This is the most valuable contribution
  of all; see the next section.
- **Fix a bug or add a feature.** Look for issues labelled
  [`good first issue`](https://github.com/guilyx/beehave/labels/good%20first%20issue)
  or [`help wanted`](https://github.com/guilyx/beehave/labels/help%20wanted).
  Comment on the issue before you start so nobody duplicates the work.
- **Improve the docs.** Fixes to wording, examples and diagrams are always
  welcome, and are a good way to learn the codebase.
- **Ask and answer questions** in
  [GitHub Discussions](https://github.com/guilyx/beehave/discussions).

For anything bigger than a bug fix, please open an issue or a discussion first.
It is much easier to agree on the approach before the code exists.

## Reporting a tree Beehave gets wrong

Use the **"Beehave produced a wrong or confusing graph"** issue form. A good
report has:

1. **The smallest tree that shows the problem.** Start from your real tree and
   delete nodes until removing any more makes the problem go away. Rename
   anything you cannot share (`Action1`, `IsReady`, ...). Ten lines of XML get
   fixed far faster than five hundred.
2. **The exact command** you ran, including any `beehave.yaml` you used.
3. **What Beehave printed** (use `-f text`; it is the easiest to read in an
   issue).
4. **What you expected**, ideally in the same `A --[outcome]--> B` form, and
   why: what does BehaviorTree.CPP actually do with this tree?
5. **Versions:** `beehave --version` and the BehaviorTree.CPP version the tree
   is written for.

A minimal tree looks like this:

```xml
<root main_tree_to_execute="Main">
  <BehaviorTree ID="Main">
    <Fallback>
      <Sequence>
        <IsReady/>
        <DoThing/>
      </Sequence>
      <Recover/>
    </Fallback>
  </BehaviorTree>
</root>
```

That tree often becomes the regression test for the fix, so it pays to keep
it small. Please do not attach trees you are not allowed to share publicly.

Security problems are different: report them privately as described in
[SECURITY.md](SECURITY.md), never in a public issue.

## Scope and the roadmap

Beehave grew in phases, and [the roadmap](docs/design/roadmap.md) still names
its work after them:

| Phase | What it delivers | Status |
| --- | --- | --- |
| 1. Action graph | Parse, flatten, walk and render BT.CPP v3, BT.CPP v4 and py_trees trees: actions with success and failure edges | released (0.1.0) |
| 2. Guards and metrics | Simplified guard formulas, exact rules for reactive nodes, loops and `Parallel`, a gap report | released (guards in 0.5.0, `beehave lint` in 0.10.0, loops, halted actions and parallel regions in 0.11.0) |
| 3. Operator view | Operator labels, a collapsed phase view, a JSON export with a schema and a viewer for ground-control UIs, live status | released (0.7.0 to 0.9.0) |
| 4a. Graph safety rules | Safety rules checked on the action graph, with a witness path | not in the package; a spike lives in `experiments/ltl` |
| 4b. Model checking | Safety properties checked with a model checker | optional |

The roadmap lists what is still open inside the released phases (the Phase 1
readability gate and the study on many real trees, for example).

This guide used to say that pull requests must stay within the current
phase. That rule no longer describes the project: phases 2 and 3 are
released while the roadmap still lists the Phase 1 gate as open, so there is
no "current phase" to stay within. The rule now is:

- **A pull request does one thing the project already agreed to**: it fixes
  a bug, or it implements an item of [the roadmap](docs/design/roadmap.md)
  whose *Needs* column is met, or it does something agreed in an issue first.
- An idea that is not on the roadmap is welcome as an issue (the feature
  request form asks where it fits). Please do not open the pull request
  before the issue is agreed.
- An item that an [open decision](docs/design/roadmap.md#open-decisions)
  blocks waits for that decision's ADR.

Beehave reads trees; it does not edit or generate them, and it is not a
replacement for Groot2. Changes in that direction are out of scope.

## Project layout

```text
src/beehave/
├── parsers/          # 1. Parse: a tree in its own format -> Document
│   ├── detect.py     #    which BT.CPP version a set of files is written in
│   ├── _btcpp.py     #    the loader the two BT.CPP parsers share: files, includes, TreeNodesModel
│   ├── btcpp_v3.py   #    BT.CPP v3: its built-in nodes and subtree syntax
│   ├── btcpp_v4.py   #    BT.CPP v4: its built-in nodes, scripts and subtree syntax
│   ├── _xml.py       #    safe XML loading with source locations
│   ├── ros.py        #    find a ROS package's directory for <include ros_pkg>
│   └── pytrees.py    #    read a live py_trees tree (the optional py-trees extra)
├── model.py          # the shared tree model: Document, Tree, Node, NodeKind, Semantics
├── flatten.py        # 2. Flatten: inline subtrees with port remapping
├── walk.py           # 3. Walk: FlatTree -> ActionGraph (continuation-passing)
├── graph.py          # ActionGraph, Vertex, Edge, guards, regions
├── conditions.py     #    what a node checks or writes, as the graph names it
├── simplify.py       # 4. Simplify: merge edges, minimise their guards
├── logic.py          #    boolean minimisation (a small BDD), standard library only
├── ids.py            # node paths and runtime ids (BT.CPP v4 UIDs, pre-order)
├── hashing.py        # content hashes of the graph and of the inlined tree
├── diff.py           # what changed between two action graphs
├── gaps.py           # the gap report: lint rules on the tree and the graph
├── rules.py          # the registry of lint rules: stable ids and descriptions
├── live/             # follow a run as actions: no transport
│   ├── tracker.py    #    node status changes -> action status events, with conformance
│   ├── wire.py       #    the Beehave Action Status wire format: Encoder, Decoder
│   ├── trace.py      #    trace lines: a recorded run as JSON Lines
│   └── replay.py     #    a trace through the tracker: timeline, events, frames
├── phases.py         # the phase view: the graph collapsed into phase visits
├── render/           # 5. Render: text, Mermaid, DOT, JSON, HTML; labels.py words vertices, guards and edges
├── viewer/           # the HTML viewer's template, style sheet and script (package data)
├── schema.py         # the JSON Schemas of the JSON output
├── schemas/          # the schema files (package data; a copy is served from docs/schema/)
├── stats.py          # metrics of one tree: size, reduction, longest guard, breakage
├── diagnostics.py    # warnings about approximations, with source locations
├── config.py         # beehave.yaml
├── ontology.py       # operator labels, phases and tags from the config
├── presets.py        # what a custom control or decorator behaves like
├── api.py            # beehave.analyze(): parse + flatten + walk + simplify in one call
├── errors.py         # the exception hierarchy
├── _escape.py        # writing untrusted names into text, Markdown and comments safely
├── cli.py            # the `beehave` command (graph, stats, ids, diff, replay, lint, trees, schema, mcp)
├── mcp.py            # `beehave mcp`: the commands above as MCP tools (needs the mcp extra)
└── __main__.py       # python -m beehave

tests/
├── conftest.py       # the Hypothesis profiles, --fail-on-skip
├── helpers.py        # what test modules share: paths, tree_xml, edges(), a few checks
├── trees.py          # the lists of trees several test modules run on (public trees, py_trees demos)
├── unit/             # one file per step, small trees written inline
│   └── __snapshots__/  # syrupy snapshots of the rendered output
├── property/         # Hypothesis tests against two reference interpreters
├── reference/        # those interpreters, their graph followers and the tree strategies (no tests)
├── integration/      # Beehave on the public trees, pinned as snapshots; the viewer in a browser
├── experiments/      # tests of the spikes under experiments/
├── tracing.py        # the reference interpreter as a trace recorder; writes the example traces
├── guards.py         # compare the guards of a simplified graph with the walk's
├── schema_check.py   # a small JSON Schema checker; `jsonschema` cross-checks it
└── fixtures/
    └── public/       # byte-identical third-party trees, under their own licenses

examples/             # aerial, mobile and manipulation trees, tested in tests/unit/test_examples.py
experiments/          # spikes that are not part of the package (ltl/: temporal safety rules)
scripts/              # the release script; refresh the graphs, the examples page, the README screenshots and the brand assets of the docs

docs/
├── guide/            # user documentation
├── design/           # architecture, node support, phase specifications, roadmap
│   └── adr/          # architecture decision records
├── research/         # notes on BT.CPP formats, py_trees, prior art
└── schema/           # the published copies of the JSON Schemas
```

This tree is checked: `tests/unit/test_contributing.py` fails when a module
of `src/beehave/` is missing from it or when it names one that is gone.

Each step has one input type and one output type, so each can be tested on
its own. The [architecture page](docs/design/architecture.md)
explains the pipeline in more detail.

## Development setup

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and
Git. uv installs the right Python for you.

```sh
git clone https://github.com/<you>/beehave.git
cd beehave
uv sync --group dev          # creates .venv with the test and lint tools
uv run beehave --version     # the CLI, from your checkout
```

We support Python 3.10 to 3.14. Python 3.10 stays until ROS 2 Humble reaches
end of life (May 2027), so do not use syntax or standard library features
newer than 3.10 (`ruff` and `mypy` are configured to catch this).

### Pre-commit hooks

We use [prek](https://github.com/j178/prek), a fast drop-in replacement for
`pre-commit` that reads the same `.pre-commit-config.yaml`:

```sh
uv tool install prek
prek install                 # run the hooks on every commit
prek run --all-files         # or run them by hand
```

`pre-commit` itself works too if you already have it.

### The checks

These are exactly what CI runs. Run them before you push:

```sh
uv run ruff format --check .   # formatting (drop --check to fix)
uv run ruff check .            # lint (add --fix for the safe fixes)
uv run mypy                    # strict type checking of src/, tests/, experiments/ and scripts/
uv run pytest --cov            # tests, with the 95% coverage floor
```

CI also runs the tests on Python 3.10 to 3.14 and on Windows, and once more
on Python 3.10 with the oldest py_trees we support. It runs the viewer tests
in headless Chromium, builds the docs in strict mode (a link to a page or an
anchor that does not exist fails), and checks that the built wheel installs,
runs and carries its data files (the schemas and the viewer). All of this is
summarised by one required check, `ci-ok`.

## The test-first workflow

We work test-first ([ADR 0007](docs/design/adr/0007-test-driven-with-a-reference-interpreter.md)):

1. **Red.** Write a test that describes the behaviour you want, and watch it
   fail for the right reason. For a bug, the test is the minimal tree from
   the report.
2. **Green.** Write the simplest code that makes it pass.
3. **Refactor.** Clean up with the tests as a safety net.

Pull requests that change behaviour without a test will be asked for one.

### Unit tests: `tests/unit/`

One file per step (`test_parser_v3.py`, `test_flatten.py`, `test_walk.py`,
...). Trees are written inline and expected graphs are written as edges, so
each test reads like the graph it expects:

```python
def test_fallback_runs_the_next_child_on_failure() -> None:
    assert edges(graph("<Fallback><A/><B/></Fallback>")) == [
        "START -> A",
        "A -success-> SUCCESS",
        "A -failure-> B",
        "B -success-> SUCCESS",
        "B -failure-> FAILURE",
    ]
```

Name tests after the behaviour (`test_inverter_swaps_outcomes`), not the
function under test.

### Property tests: `tests/property/`

`test_walk_matches_execution.py` generates random trees and random outcomes
with [Hypothesis](https://hypothesis.readthedocs.io/), runs them in a small
reference interpreter (`tests/reference/`), and checks that following the action graph visits the
same actions and ends with the same result, with exactly one matching edge at
every step. The interpreter is the executable definition of "what the tree
does", so keep it small and obviously correct.

If Hypothesis finds a failure, it prints the smallest example it could find.
Turn that example into a unit test before you fix the bug.

The property tests run under one of three Hypothesis profiles, registered in
`tests/conftest.py` and picked with the `HYPOTHESIS_PROFILE` environment
variable:

| Profile | Examples | Used for |
| --- | --- | --- |
| `ci` (the default) | the same on every run, as many as each test asks for | CI, and a plain `uv run pytest` |
| `dev` | the same on every run, a tenth of them | a fast local run while you work |
| `nightly` | random, five times as many | the weekly [random run](.github/workflows/property-random.yml) |

```sh
HYPOTHESIS_PROFILE=dev uv run pytest        # quick
HYPOTHESIS_PROFILE=nightly uv run pytest    # look for new counterexamples
```

CI is deterministic on purpose: a red run there means the change broke
something, and a release is never skipped because of an unlucky draw. New
counterexamples are looked for by the weekly run, which opens an issue when it
finds one. Run the `nightly` profile yourself when you change the walk, the
tracker or the reference interpreter.

Under `nightly` one example may run for two minutes at most
(`HYPOTHESIS_EXAMPLE_TIMEOUT=30` sets another limit, in seconds, under any
profile; not on Windows). A random tree that sends the code, or a test
helper, into an endless loop is then reported like any other failure, with
the smallest tree that does it.

### Snapshot tests

The rendered text, Mermaid, DOT and JSON for reference trees are pinned with
[syrupy](https://github.com/syrupy-project/syrupy) under
`tests/unit/__snapshots__/`. When you change the output on purpose:

```sh
uv run pytest --snapshot-update
git diff tests/unit/__snapshots__/
```

**Review the diff line by line** and commit it with your change. Reviewers
read snapshot diffs as carefully as code: they are the user-visible output.
Never run `--snapshot-update` just to make a red test green.

Tests that compare against files in `tests/golden/` are refreshed the same
way, with `uv run pytest --update-golden`.

## Adding support for a node type

Say BT.CPP has a built-in node Beehave does not know yet. The change touches
four places, each driven by a failing test:

1. **Open an issue** with the node's name, a link to its implementation in
   BT.CPP, and a minimal tree that uses it. Agree on whether the walk can model
   it exactly or must approximate it.
2. **Parser.** In `tests/unit/test_parser_v3.py`, write a test that the node
   parses with the right `NodeKind` and `Semantics` and that a wrong number of
   children is rejected. Then register it in `BUILTINS` in
   `src/beehave/parsers/btcpp_v3.py` with the `_control`, `_decorator` or
   `_leaf` helper and its child limits. If its behaviour is genuinely new, add
   a member to `Semantics` in `src/beehave/model.py`.
3. **Walk.** In `tests/unit/test_walk.py`, write the edges you expect. Then add
   the rule to `_Walker.compile` in `src/beehave/walk.py`. Most rules are a
   choice of success and failure continuations; the
   [walk rules table](docs/design/walk.md#the-walk)
   shows the existing ones.
   - If the walk cannot model the node exactly, walk it with the closest
     approximation **and** add it to `_APPROXIMATIONS` with a one-line
     explanation, so users get a diagnostic. Beehave never approximates
     silently ([ADR 0004](docs/design/adr/0004-approximate-and-report.md)).
   - If the rule is exact, teach the reference interpreter in
     `tests/reference/interpreter.py` about the node and add it to the tree
     strategy in `tests/reference/strategies.py`. An exact rule is not done until the property test
     covers it.
4. **Docs and changelog.** Add the node to the *Node support* table (and the
   walk rules table if it has a new rule) in `docs/design/walk.md`, and add
   a line under `## [Unreleased]` in `CHANGELOG.md`.

Custom (user-defined) nodes need no code: they are classified by
`beehave.yaml`, the XML form or `<TreeNodesModel>`.

### The JSON Schema and the viewer

The JSON output is a contract. `tests/unit/test_schema.py` renders every
example and public tree and checks it against
the schema of the version Beehave writes
(`src/beehave/schemas/action-graph-3.json` today), with simplified and with
raw guards, in a strict form that refuses any
field the schema does not describe. So a new field needs a schema entry in
the same change, and a copy of the schema in `docs/schema/`. Only add
fields: removing or redefining one is a new major version
([ADR 0018](docs/design/adr/0018-phase-view-schema-and-viewer.md)).

The HTML viewer (`src/beehave/viewer/`) is plain JavaScript with no build
step. `tests/unit/test_viewer.py` checks what Python embeds and escapes.
`tests/integration/test_viewer_browser.py` runs the script in a headless
browser. CI runs it in its own job ("Viewer in a browser"). Locally it is
skipped unless Playwright and Chromium are installed; they are in the
`browser` dependency group, not in `dev`, because Chromium is a large
download. When you change `viewer.js`:

```sh
uv run --group browser playwright install chromium
uv run --group browser pytest tests/integration/test_viewer_browser.py --fail-on-skip
```

`--fail-on-skip` (from `tests/conftest.py`) turns a skipped test into a
failure, so a missing browser cannot pass for a green run.

## Documentation and design decisions

The docs live in `docs/` and are built with [Zensical](https://zensical.org/)
from `mkdocs.yml`. The docs tools need Python 3.11 or newer:

```sh
uv run --python 3.13 --group docs zensical serve            # live preview
uv run --python 3.13 --group docs zensical build --clean --strict   # what CI runs
```

`--strict` fails the build on a link to a page or an anchor that does not
exist.

- User-facing behaviour changes need a docs update in the same pull request.
- The Examples page of the site (`docs/guide/examples.md`) is written from
  `examples/README.md`: edit the README, then run
  `python3 scripts/sync_examples_page.py`. A test fails when the two differ.
- What Beehave does with each node type today is in
  `docs/design/walk.md`. `docs/design/phase-1.md` is a historical document;
  do not update it.
- Write short sentences and show real output. If you add an example, run it
  and paste what Beehave actually prints.
- The screenshots at the top of the README are made by
  `scripts/readme_hero.py` (it needs Playwright and Pillow); run it again
  when the viewer changes how it looks.
- **Design decisions are recorded as ADRs** in `docs/design/adr/`. A change to
  the architecture, the tree model, the walk, or the public API needs an ADR:
  copy `docs/design/adr/template.md`, take the next number, and open it as its
  own pull request (or as the first commit of the feature pull request).
  Discussion happens on that pull request. ADRs are never deleted; a decision
  that changes gets a new ADR that supersedes the old one.

## Commits and pull requests

### Commit messages

We use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/):

```text
<type>(<optional scope>): <summary in the imperative, lower case, no period>
```

| Type | For |
| --- | --- |
| `feat` | a new user-visible capability |
| `fix` | a bug fix |
| `docs` | documentation only |
| `test` | tests only |
| `refactor` | code changes that neither fix a bug nor add a feature |
| `perf` | performance |
| `build` | packaging, dependencies, uv |
| `ci` | GitHub Actions and other automation |
| `chore` | anything else |

Common scopes: `parser`, `flatten`, `walk`, `render`, `stats`, `cli`, `api`,
`config`. Mark breaking changes with `!` (`feat(cli)!: ...`) and explain them
in a `BREAKING CHANGE:` footer. Breaking means breaking for someone who uses
the last release: reshaping something that only exists on your branch, or
that `main` has not released yet, is not a breaking change, so leave the `!`
out. Examples from our history:

```text
feat(flatten): inline SubTree and SubTreePlus with port remapping
test: check the action graph against a reference interpreter
```

### Pull requests

- Keep each pull request to one change. Small pull requests get reviewed
  quickly; large ones wait.
- Link the issue it closes (`Closes #123`).
- Fill in the pull request template checklist: tests first, all checks green,
  docs and `CHANGELOG.md` updated, and the change is a roadmap item or was
  agreed in an issue.
- Add a line to `CHANGELOG.md` under `## [Unreleased]` for anything a user
  would notice. Tests, CI and refactors usually do not need one.
- `ci-ok` must be green before merge. A maintainer reviews every pull request.
- Make the pull request title a Conventional Commit too: it becomes the
  commit message when the pull request is squash-merged.
- Be patient and kind in review, in both directions. Reviews are about the
  code, never the person.

## Licensing of contributions

Beehave is licensed under the [Apache License 2.0](LICENSE). We do not ask
for a Contributor License Agreement or a DCO sign-off. Section 5 of the
license already says that any contribution you intentionally submit to the
project is licensed under the same terms ("inbound = outbound"). By opening a
pull request, you confirm that you have the right to submit the work under
that license.

If you add third-party files (for example, test trees from another project),
keep their license next to them under `tests/fixtures/public/` and say so in
the pull request.

## How releases are made

Releases are automatic. Every push to `main` runs the
[release workflow](.github/workflows/release.yml), which reads the
Conventional Commits made since the last `vX.Y.Z` tag and picks the version:

| Commits since the last release | Bump | Example |
|---|---|---|
| a breaking change: `feat!:`, `fix(api)!:` or a `BREAKING CHANGE:` footer | major (minor while we are at 0.x) | 1.4.2 → 2.0.0 |
| at least one `feat` | minor | 1.4.2 → 1.5.0 |
| at least one `fix` or `perf` | patch | 1.4.2 → 1.4.3 |
| only `docs`, `test`, `ci`, `build`, `chore`, `refactor`, `style` | none | |

**Only a commit that changes what ships can release.** A `feat`, `fix`, `perf`
or breaking commit counts only if it changes a file under `src/`, or the
tables of `pyproject.toml` that describe the package (`[project]`,
`[build-system]`, `[tool.uv.build-backend]`). The dependency groups and the
settings of pytest, ruff, mypy and coverage do not count, and neither does
anything else in the repository: docs, tests, examples, experiments,
workflows, scripts, `uv.lock`. The rule looks at the files, not at the scope
you typed, so `feat(experiments): ...` or a `fix:` to a guide never publishes
a package that is the same as the last one, and a `fix(docs): ...` that
corrects a docstring under `src/` does release. Still, pick the honest type:
a change to the docs is `docs:`, not `fix:`.

**A breaking change must be written down.** When the commits that ship
include a breaking change, the release stops unless the `## [Unreleased]`
section has a `### Changed` or a `### Removed` heading, which is where the
changelog promises to describe them. Say there what breaks and what to do
instead. CI runs the same check on every pull request:

```sh
python3 scripts/release.py check
```

The first release is the version in `pyproject.toml` without its `.devN`
suffix. When a release is due, the workflow:

1. runs CI on the pushed commit;
2. sets the version (`uv version`, which updates `pyproject.toml` and
   `uv.lock`);
3. renames `## [Unreleased]` in `CHANGELOG.md` to `## [X.Y.Z] - YYYY-MM-DD`,
   adds a fresh `## [Unreleased]` above it and updates the links at the
   bottom. If nobody wrote anything under Unreleased, the notes are written
   from the `feat`, `fix`, `perf` and breaking commits that ship. It also
   sets `version` and `date-released` in `CITATION.cff`;
4. commits this as `chore(release): X.Y.Z`, tags it `vX.Y.Z` and pushes both;
5. builds the sdist and wheel from the tag, and installs and runs the wheel
   in a separate job;
6. publishes them to PyPI with trusted publishing and attestations, signs
   them with Sigstore, and creates the GitHub Release with the signed files
   and the changelog section as release notes.

The workflow ends with a job called **Release outcome**. It fails, and says
why in the run summary, whenever a release was due and did not happen:

- CI failed or was cancelled on a commit that asked for a release. Nothing
  was tagged. Re-run the failed jobs, or fix `main`: the next green run
  releases everything since the last tag.
- `main` moved on while CI was running. The run of the newer commit releases
  instead; check that it does.
- The tag was pushed, and building, the smoke test, PyPI or the GitHub
  Release then failed. A plain re-run would find nothing left to release, so
  start the workflow by hand from `main` with the tag:

  ```sh
  gh workflow run release.yml --ref main -f tag=v1.4.3
  ```

  This builds the tag again and publishes what is missing: files already on
  PyPI are skipped, and a GitHub Release that already exists is left alone.

Started by hand without a tag, the workflow does what a push to `main` does.

So the commit messages that land on `main` decide the release. With merge
commits every commit of the branch counts; with squash merges the pull request
title does. Check them before merging. To see what would be released:

```sh
python3 scripts/release.py next   # prints the next version, or nothing
```

It also says, on standard error, which `feat`, `fix` or `perf` commits it left
out because they change nothing that ships.

Versions follow [PEP 440](https://peps.python.org/pep-0440/) and
[Semantic Versioning](https://semver.org/). While we are at 0.x, a minor
release may contain breaking changes; they are always called out in the
changelog. Pre-releases are still cut by hand: set the version
(`uv version 0.2.0rc1`), add a `## [0.2.0rc1]` changelog section, merge that,
then push a signed tag (`git tag -s v0.2.0rc1 -m "Beehave 0.2.0rc1" && git push
origin v0.2.0rc1`). The same workflow publishes it and marks it as a
pre-release on GitHub.
