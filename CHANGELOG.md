# Changelog

All notable changes to Beehave are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
(with [PEP 440](https://peps.python.org/pep-0440/) version strings). While the
version is 0.x, a minor release may include breaking changes; they are always
listed here under **Changed** or **Removed**.

## [Unreleased]

### Added

- Simplified guards (Phase 2). The edges that join the same two vertices with
  the same outcome are merged into one, and its guard is simplified:
  `A and B` plus `A and not B` becomes `A`, `A` plus `not A and B` becomes
  `A or B`, a check that decides nothing is dropped, and a guard that always
  holds disappears. A guard is now a formula, written
  `failure and (BatteryLow or not GpsOK)`. Only checks the walk treats as the
  same are combined: two scripts, two nodes that keep their own state
  (`WasEntryUpdated`, a bookkeeping action's result) and a condition read
  again after a blackboard write stay separate checks. The simplified graph
  is checked against the reference interpreter like the walk's, and its
  guards against the walk's by truth table
  ([ADR 0016](docs/design/adr/0016-simplified-guards.md)).
- `--raw-guards` on `beehave graph`, `stats` and `diff`, and
  `beehave.analyze(..., simplify=False)`, give the graph as the walk finds
  it: one edge per way through the tree. `beehave.simplify_guards(graph)` is
  the step on its own.
- A merged guard over more than 16 distinct checks is left as the walk found
  it, and a `guard-not-simplified` diagnostic (severity `info`) says so;
  `max_guard_atoms` changes the cap from Python.
- `Condition.epoch` and, in JSON, `edges[].guard[][].epoch`: how many
  blackboard writes come before a check. The same condition before and after
  a write is two checks.
- `beehave stats` says whether the longest guard is simplified, and its JSON
  has `simplified_guards`.
- Loops are drawn: `RetryUntilSuccessful`, `Repeat`,
  `KeepRunningUntilFailure` and the loop presets (`until_success`,
  `poll_until_success`, `loop_until_flag`) are edges back to their child. A
  bounded loop guards the edge with its count (`fewer than 3 attempts failed`)
  and its exit with the opposite (`3 attempts failed`). A BT.CPP memory
  sequence right below a retry resumes at the child that failed. The graph can
  now have cycles.
- Halted actions: an action below a `ReactiveSequence` or a `ReactiveFallback`
  (and a py_trees composite without memory) has `halted` edges, taken while it
  runs when an earlier child changes its answer:
  `TakeOff --[halted and IsBatteryCritical]--> LandNow`. `Outcome.HALTED` is
  the first outcome other than success and failure; the set is open.
- Parallel regions: the actions under a `Parallel` or a `ParallelAll` are
  grouped in a region (`ActionGraph.regions`, `Vertex.region`, `Edge.branch`,
  `VertexKind.PARALLEL`), drawn as a Mermaid `subgraph` and a Graphviz
  cluster. The region's thresholds say when it succeeds or fails, and edges
  leave it like an action. A `Parallel` whose children only check something
  is a guard.
- A second reference interpreter in the property tests ticks the tree
  (actions take time, conditions change, nodes are halted) and checks every
  start, end and halt against the graph, for the way loops go round in BT.CPP
  v3, BT.CPP v4 and py_trees.

### Changed

- **Breaking:** `beehave graph`, `stats`, `diff` and `beehave.analyze()` now
  simplify guards by default. A tree with several ways between two actions
  gets fewer transitions and other guards than before; pass `--raw-guards` or
  `simplify=False` for the previous edges.
- **Breaking:** the JSON output is `beehave.action-graph` version 2.
  `edges[].guard` is a list of alternatives, each a list of terms (it was a
  flat list of terms): the guard holds when every term of one alternative
  does, and `[]` still means no guard. Each term has an `epoch`, and the
  document has `"guards": "simplified"` or `"raw"`.
- **Breaking:** the graph hash is version 2: it covers the alternatives of a
  guard and the epoch of each term. **The graph hash of every tree changes**,
  including trees whose graph is the same as before; hashes made by earlier
  versions cannot be compared with new ones. Tree hashes are unchanged.
- **Breaking:** in Python, `Edge.guard` is a `beehave.Guard` (`alternatives`,
  `literals`, `conditions`, `holds()`, `str()`), no longer a tuple of
  `Literal`. Replace `for lit in edge.guard` with
  `for lit in edge.guard.literals`, or evaluate the guard with
  `edge.guard.holds(...)`.
- `beehave diff` compares a guard one alternative at a time; its output
  format and its JSON are unchanged.
- **Breaking:** the graph of a tree with a loop, a reactive node or a
  `Parallel` changed: it has edges back, `halted` edges and regions. The
  graph hash stays version 2; it covers regions and branches only where a
  graph has them.
- **Breaking:** in the JSON document (still `beehave.action-graph` version 2,
  with the guards above), nodes have `region`, edges have `branch`, there is
  a `regions` list, an edge's `outcome` can be `halted`, and a node's `kind`
  can be `parallel`, `branch_success` or `branch_failure`.
- These nodes are no longer reported as approximated when the walk can draw
  them exactly, so `beehave stats` counts fewer approximated nodes (none for
  the drone example). They are still reported, with the reason, in the cases
  listed in ADR 0021: for example two actions in a row under a reactive node,
  a loop count read from the blackboard, a `Parallel` without its threshold,
  py_trees parallels.
- `loop_until_flag` checks its flag on every tick while its child runs, as
  documented: a running action has a `halted` edge guarded by the flag.
- A py_trees tree and its BT.CPP twin can differ where the libraries do: a
  py_trees `Retry` waits a tick between two attempts, so a reactive composite
  above it is checked in between.
- `beehave diff` reports halted transitions, edges that start a branch
  (`branch 1`) and parallel regions (matched by path, like actions).

### Fixed

- An `<include ros_pkg=...>` whose package directory is relative (for example
  `packages: {my_pkg: .}` in `beehave.yaml`) is found again from a tree in a
  subfolder. The package path was resolved a second time from the including
  file's folder, so the include was reported as missing.

## [0.4.0] - 2026-11-13

### Added

- Bookkeeping actions: `bookkeeping:` in `beehave.yaml` lists actions that do
  not act on the world (logging, blackboard helpers). They are left out of the
  graph and the edges through them are joined up, so the next action named on
  an edge is a real one. When one may fail, its result is a guard on those
  edges (`LogMessage succeeded`); `never_fails: true` drops the guard.
- Graph diff: `beehave diff OLD NEW` and `beehave.diff_graphs(old, new)`
  compare two action graphs, matching actions by stable path: actions added,
  removed, moved or changed, transitions added and removed, changed guards,
  actions and ends that became reachable or unreachable, and a transition
  score (precision, recall, F1). Text, Markdown and JSON, and `--exit-code`
  for CI. Checks that belong to one node (`WasEntryUpdated`, a bookkeeping
  action's result) are keyed by its stable path, so they match across
  versions too.

## [0.3.0] - 2026-11-13

### Added

- Bookkeeping actions: `bookkeeping:` in `beehave.yaml` lists actions that do
  not act on the world (logging, blackboard helpers). They are left out of the
  graph and the edges through them are joined up, so the next action named on
  an edge is a real one. When one may fail, its result is a guard on those
  edges (`LogMessage succeeded`); `never_fails: true` drops the guard.

## [0.2.0] - 2026-11-13

### Added

- Content hashes: `beehave.graph_hash(graph)` hashes the action graph and
  `beehave.tree_hash(tree)` the inlined tree in canonical XML
  (`beehave.canonical_xml(tree)`). Layout, attribute order, comments and file
  names do not change them. The JSON output carries both as `graph_hash` and
  `tree_hash`, and `beehave graph --print-hash` prints them.
- Presets: `nodes:` in `beehave.yaml` says what a custom control or
  decorator behaves like (`behaves_like: <preset>`, or the short form
  `Name: <preset>`), so it is walked by that rule instead of being
  approximated. Presets for the built-in nodes, Nav2's `PipelineSequence` and
  `RoundRobin`, and generic patterns: `until_success`, `poll_until_success`,
  `loop_until_flag` (with `flag_port` and `exit`) and
  `parallel_first_success`. Loops are walked up to where the child starts
  again and reported when an edge back to it is missing. Nodes under `nodes`
  are the project's own, so a v3 project's custom `ParallelAll` no longer
  makes the file read as v4. Works for py_trees classes too.

## [0.1.0] - 2026-11-12

The first release: Phase 1 of the roadmap, the action graph, for
BehaviorTree.CPP v3 and v4 and for py_trees.

### Added

- BehaviorTree.CPP v3 XML parser. It follows `<include>` tags (including
  `ros_pkg` ones, through the package's directory), reads
  `<TreeNodesModel>` to classify custom nodes, checks the structure BT.CPP
  itself checks (number of children, required IDs), keeps source locations
  for messages, and refuses DTDs.
- Loading follows BT.CPP 3.8: includes load before the including file's
  trees, the first definition of a duplicate tree ID wins (with a warning),
  and compact subtree references are accepted with a warning.
- Subtree flattening: `SubTree` and `SubTreePlus` are inlined with their port
  remapping, including `__autoremap`, `__shared_blackboard` and `${key}`.
  Remapping mistakes BT.CPP accepts silently are reported.
- Continuation-passing walk from a flattened tree to an action graph: actions
  become vertices with success and failure edges, and conditions become
  guards on those edges instead of boxes. Nodes Phase 1 can only approximate
  (reactive nodes, `Parallel`, loops, unknown custom nodes) are walked with a
  documented approximation and always reported as diagnostics.
- BehaviorTree.CPP v4 XML parser, with every node BT.CPP 4.10 registers.
  `parse_file`, `parse_string`, `analyze` and the CLI detect the version, by
  the `BTCPP_format` marker or by v4-only nodes, attributes and port values,
  and refuse files that mix versions. Pre- and post-conditions are kept as
  scripts, the last definition of a duplicate tree wins, and v3-only nodes are
  refused with a pointer to their v4 form.
- v4 subtree remapping: `{=}`, `{@key}`, local literals, and `_autoremap`,
  which keeps private keys local. Keys inside scripts are remapped too.
- The `SKIPPED` status: the walk passes a third continuation, so a Sequence
  or a Fallback whose children are all skipped is skipped, and pre-conditions
  (`_failureIf`, `_successIf`, `_skipIf`, `_while`) wrap a node in BT.CPP's
  order. Script guards read as BT.CPP writes them (`battery < 20`,
  `!(battery < 20)`), and a blackboard write ends what earlier checks decide.
  A `SKIPPED` terminal is drawn when a tree can be skipped.
- Walk rules for `TryCatch`, `Precondition`, `SkipUnlessUpdated`,
  `WasEntryUpdated`, `Loop*`, `ParallelAll`, `RunOnce`, `Script`,
  `ScriptCondition` and `Sleep`. Constructs that make BT.CPP throw are
  reported as errors.
- A py_trees adapter: `beehave.from_py_trees()` and
  `beehave.analyze_py_trees()` read a live tree without running it, and
  `beehave graph --py-trees module:function` (with `--kwargs`) imports a
  factory and calls it. py_trees 2.2 and newer, as the optional extra
  `beehave-bt[py-trees]`. Composites, decorators and blackboard checks are
  mapped; user behaviours are actions unless the config lists their class or a
  base class under `conditions`.
- py_trees XML is refused with a pointer to `--py-trees`.
- Every example exists in BT.CPP v3, BT.CPP v4 and py_trees, and the tests
  check that all versions give the same graph.
- `<include ros_pkg="…">` is followed like BT.CPP does: the package is found
  from `packages:` in `beehave.yaml` or `--package NAME=DIR`, then from a
  sourced ROS 2 (`AMENT_PREFIX_PATH`) or ROS 1 (`ROS_PACKAGE_PATH`)
  workspace. A package that cannot be found is reported with how to fix it.
- A folder can be passed wherever a file can: every `.xml` file directly in
  it is read, for applications that register a folder of trees from code
  (Nav2's `bt_search_directories`, the BehaviorTree.ROS2 samples).
- When a subtree is missing, the error names the includes that were not
  followed.
- Renderers for plain text, Mermaid, Graphviz DOT and JSON.
- The `beehave` command line: `beehave graph` (the action graph in any
  format), `beehave stats` (size, reduction, longest guard and approximated
  nodes, also as JSON) and `beehave trees` (list the trees in the files).
- An optional per-project `beehave.yaml` to declare which custom nodes are
  conditions or actions.
- A typed Python API: `beehave.analyze()` and each pipeline step on its own.
- Property-based tests (Hypothesis) that check the action graph against a
  reference interpreter on random trees and outcomes, plus snapshot tests of
  every output format.
- Node ids: every action and every guard condition records the node it comes
  from (`Vertex.node`, `Condition.node`, a `NodeRef`): a stable path that
  survives edits elsewhere in the tree, its BT.CPP v4 UID and `fullPath()`,
  and its pre-order index from 0. `beehave.runtime_ids(tree, scheme)` maps
  every id of the instantiated tree to its node, controls and conditions
  included, with `IdScheme.BTCPP_V4` (from 1) or `IdScheme.PREORDER` (from 0);
  `ActionGraph.vertex_for()` and `vertex_at()` find an action by id or path.
  The JSON output carries them as `tree_node`, and `beehave ids` lists them.
- Integration tests on public BT.CPP, Groot and Nav2 trees, with the Phase 1
  metrics recorded in the docs; on 39 public v4 trees, with v3/v4 pairs that
  must give the same graph; and on the py_trees demos.

[Unreleased]: https://github.com/guilyx/beehave/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/guilyx/beehave/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/guilyx/beehave/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/guilyx/beehave/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/guilyx/beehave/releases/tag/v0.1.0
