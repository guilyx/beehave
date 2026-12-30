# Changelog

All notable changes to Beehave are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
(with [PEP 440](https://peps.python.org/pep-0440/) version strings). While the
version is 0.x, a minor release may include breaking changes; they are always
listed here under **Changed** or **Removed**.

## [Unreleased]

## [0.12.0] - 2026-12-30

### Added

- Python API: `beehave` now exports the types its functions already return
  (`Diagnostic`, `Document`, `Tree`, `Node`, `NodeKind`, `Semantics`,
  `SourceLocation`, and `ActionChange`, `GuardChange`, `Transition`,
  `TransitionScore`, `VertexKey` and `Term` of a `GraphDiff`), plus
  `config_from_dict` and `SourceFormat`, which names the three source
  formats. The functions that write a vertex, a guard or a transition the
  way the renderers do are public in `beehave.render.labels`. Vertices and
  action graphs can be hashed.
- `beehave mcp`: an MCP server, so a coding assistant can read the tree it is
  editing. Five read-only tools — `list_trees`, `analyze_tree`,
  `after_failure`, `lint_tree` and `diff_trees` — answer with the same JSON the
  matching commands write. `--root` is the only folder they open, and they
  refuse any path that leaves it, through `..` or a symlink. Needs the new
  `mcp` extra (`pip install 'beehave-bt[mcp]'`), and so Python 3.11 or newer;
  Beehave itself still needs nothing but PyYAML.

## [0.11.2] - 2026-12-17

### Changed

- File names in locations (`location.file` in the JSON documents and in the
  HTML page, `file:line` in warnings, errors and lint findings) no longer
  carry the absolute path of a file that is under the current folder. A file
  given by an absolute path, and an `<include ros_pkg=...>` found in a
  package, are written without `.` and `..`, and from the current folder
  when they are under it: `pkg/trees/dock.xml` instead of
  `/home/me/ws/proj/../pkg/trees/dock.xml`. A relative path is written as
  it was given, as before, and a file outside the current folder keeps its
  (normalised) absolute path. Graph and tree hashes do not depend on file
  names and are unchanged.

### Fixed

- A trace line whose `t` is `NaN`, `Infinity` or a number too large for a
  float is a `TraceError` with its line number, not a `ValueError` further
  on.
- `beehave replay --sync-period` refuses `nan`, `inf` and negative numbers
  as a usage error.
- Input that used to end in a Python traceback is now a one-line error and
  exit code 1:
  - a tree file in an encoding the XML parser does not read (`UTF-7`,
    `shift_jis`, an unknown name) is a `ParseError`;
  - elements nested more than 256 deep are a `ParseError` with the line
    (the deepest public tree in the test corpus nests 14), and a tree that
    is too deep for a later step is a `FlattenError` or a `BeehaveError`
    instead of a `RecursionError`. Before, up to about 320 levels worked
    for some nodes and fewer for others, depending on how deep the caller
    already was;
  - a config file that is not UTF-8, is nested too deeply or holds a number
    YAML cannot build is a `ConfigError`;
  - a trace line that is nested too deeply or holds a number with thousands
    of digits, and a trace file that is not UTF-8, are a `TraceError`;
  - `-o` into a folder that does not exist, on every command, is
    `cannot write FILE: No such file or directory`.
- A tracker that runs for days no longer grows with what the link sends.
  `Tracker.unknown` lists the first 1,000 distinct ids that are not in the
  tree (and finds one in constant time: 60,000 of them took 11 s), with the
  transitions on further ones counted in `Tracker.unknown_more`;
  `Tracker.deviations` holds the 10,000 most recent deviations
  (`max_deviations`, `None` to keep all), and `Tracker.deviation_count`
  counts every one. `replay` keeps every deviation of its trace, so its
  report and its exit code are unchanged.
- `beehave replay` writes the timeline of a long run in one pass. An action
  that started and stopped 100,000 times in one run took minutes (each step
  searched all the steps before it); it now takes seconds, with the same
  text.
- A transition whose guard is one way through thousands of checks is
  simplified without recursing once per check.
- An error or warning that quotes several lines (a YAML syntax error) is
  printed on one line, with `\n` where the lines broke.

### Security

- A small tree can no longer make the analysis run for minutes or use up the
  memory. The search for the transitions of a graph has a budget of steps
  (`max_steps`, 1,000,000 by default, a parameter of `analyze`,
  `analyze_py_trees`, `build_graph` and `find_gaps`) that also counts the
  ways through the checks that lead nowhere; when it runs out, the graph is
  truncated there and a `too-many-paths` diagnostic says where. A tree that
  has more than 100,000 nodes once its subtrees are inlined is refused with a
  `FlattenError` (`max_nodes`, a parameter of `analyze` and `flatten`); the
  largest public tree in the test corpus has 62 nodes and takes about 1,000
  steps. A chain of thousands of checks is no longer a `RecursionError` in
  the walk.
- `beehave replay -f frames` and `-f binary` no longer loop on a jump in the
  trace's clock. A trace that went from 0 to a Unix time asked for a hundred
  million HELLO and STATE pairs, and a time of `Infinity` never ended. The
  number of pairs in a gap is now worked out, a replay has at most 10,000
  periodic pairs (`beehave.live.replay.MAX_PERIODIC_SYNCS`), and a gap that
  asks for more than what is left gets one pair, at the last time the timer
  would have fired. A trace within that number gives the same frames as
  before.
- A tree ID can no longer write into a Mermaid or DOT file outside the
  labels. It is in the comment at the top of both, and a line break in it
  (`&#10;` in XML, or any py_trees name) ended the comment: the rest of the
  ID was read as part of the diagram, a second `digraph` with a
  `javascript:` link, or a Mermaid `%%{init: ...}%%` directive. Control
  characters in the comment are now written out (`\n`), and the Mermaid
  comment never has two `%` in a row. Quoted labels were already safe.
- `beehave diff -f markdown` and `beehave lint -f markdown` no longer let a
  name from a tree write Markdown into the pull-request comment they are
  made for. A name with a backtick and a line break in it ended its code
  span and went on as a heading, a link, an image, raw HTML and an
  `@mention`, under the name of whoever posts the comment. Every name is now
  a code span with a delimiter longer than any run of backticks inside, with
  control characters written out; the message of a lint finding has its
  Markdown characters escaped, and its words with `@`, `://` or `www.` are
  code spans. A location such as `<string>:1` is now written `\<string>:1`,
  which reads the same once rendered.
- Text that Beehave prints can no longer drive a terminal or forge a line of
  a CI log. A name with a line break in it started a line of its own
  (`::error file=...` is a command to a GitHub Actions runner), and escape
  sequences and C1 controls from a tree, a config label or a trace went out
  as they came. In the text graph, `trees`, `ids`, `stats`, the text of
  `lint`, `diff` and `replay`, and every warning and error line, control
  characters inside a name are now written out (`\n`, `\x1b`, `\x9b`), so
  each line Beehave writes stays one line. In Mermaid a line break inside a
  label is a `<br/>`, and other control characters in Mermaid and DOT labels
  are written out. JSON output is unchanged.
- The HTML viewer can be told who may send it status events.
  `beehave graph -f html --allowed-origin https://gcs.example`
  (`to_html(graph, allowed_origin=...)`) makes the page take `postMessage`
  events only from its parent window at that origin, and post `ready` to
  that origin instead of `*`. Without the option the page behaves as before
  and takes events from any window that holds a reference to it; the guide
  now says what such a window can do (forge the status and the end of the
  mission, hide the real status behind the "another version" banner) and
  what an embedding page should do. A text of many events is drawn once and
  messages are drawn at most once per frame, so a flood of events no longer
  freezes the page. The JavaScript API is unchanged.
- An `<include>` still goes wherever it points (containment would break
  trees that include `../subtrees/x.xml`), but it says less about files that
  are not yours. For an included file outside the folders of the input files
  and of the packages, that is not XML or whose top element is not `<root>`,
  the error is `included file is not a behavior tree file`, without the top
  element, the parser's message or a line number. `SECURITY.md` and the
  subtrees guide now say what an include can reach and what a tree's author
  can learn from the errors; `SECURITY.md` also lists the limits above.
- `SECURITY.md` gives the Sigstore identity that releases are really signed
  with. A release is made by a workflow run on `main`, so the identity is
  `…/release.yml@refs/heads/main`; the page said `@refs/tags/vX.Y.Z`, which
  cannot verify any release made so far. The new recipe is read off the
  workflow and says so; it also shows how to print the identity of a bundle.
- The experimental LTL export (`experiments/ltl`, not in the package) no
  longer lets a name end a comment of the SMV model and add statements
  (`MODULE main`, a second `LTLSPEC`): control characters in comments are
  written out. Its pattern for the atoms of a free-form rule is read in one
  pass; a rule with 400 spaces after `at(` took 27 s.

## [0.11.1] - 2026-12-17

### Changed

- The published schema of version 2 documents (`action-graph-2.json`:
  `beehave schema --document-version 2`, `beehave.json_schema(version=2)`,
  and the copy on the docs site) changed: `operator` on nodes,
  `operator_label` and `text` on guard terms, and `phase_view` are now
  optional. Beehave 0.7 and 0.8 added them without a new version, and the
  schema required them, so it refused the documents Beehave 0.5.0, 0.6.0 and
  0.7.0 wrote. It now accepts a version 2 document of every release that
  wrote one (0.5.0 to 0.10.0; one of each is validated in the tests). A
  reader of version 2 must not rely on those four fields. Version 3, what
  Beehave writes, is unchanged.
- `beehave stats` counts a node the walk reports with `runtime-error` (a
  loop preset without its flag port, a `Parallel` whose thresholds cannot be
  met…) under `approximated`, as `beehave lint` and the live tracker already
  did, and it counts nodes: a node with two diagnostics is one node. There
  is now one definition of "approximated" (`beehave.diagnostics`:
  `APPROXIMATING`, `INEXACT`, `approximations`, `approximated_paths`) that
  `stats`, `lint`, the tracker and the LTL spike share. The `approximated`
  line of a tree with such a node changes; none of the example or public
  trees has one, so no pinned output changed. The LTL spike now lists
  unknown custom nodes and run-time errors among its assumptions.
- `examples/beehave.yaml` lists `LandNow` under `safety: actions:`. It had
  `kind: safety` in the ontology only, which is a tag for operators and does
  not make a safety action, so with the examples' config the drone's gap was
  a warning and `beehave lint --exit-code --fail-on error` exited with 0.
  It is now the `safety-fall-through` error the lint guide shows, and that
  command exits with 3. Without `-c` nothing changes.
- A new info diagnostic, `ontology-safety-kind`, says when an action of the
  tree has an ontology entry with `kind: safety` and is not listed under
  `safety.actions`. `beehave.apply_ontology` takes the safety actions as an
  optional `safety=` argument for this; `beehave.analyze` passes the
  config's.

### Fixed

- Nested loops of one kind no longer print guards that read as a
  contradiction or say one check for two. With a `RetryUntilSuccessful`
  inside another (or a `Repeat` inside a `Repeat`), an edge can carry both
  counts, and with equal counts it read
  `3 attempts failed and fewer than 3 attempts failed`. Each count is now
  written with its loop, by name or stable path:
  `leg: 3 attempts failed and mission: fewer than 3 attempts failed`. This
  is the text of the guard in every output (text, Mermaid, DOT, the JSON
  `text` and `condition` of the term, the viewer, replay hints). A loop that
  is not inside another of its kind reads as before; keys, the graph hash
  and `beehave diff` do not change.
- `beehave graph -f json --view phases` no longer fails with "the phase view
  needs an ontology" when the config has none, or gives no action a phase.
  JSON always carries both views, so it now succeeds like `-f json` does and
  writes `"phase_view": null`.
- `beehave ids` shows the vertex of a `Parallel` node (`r1`) in the `VERTEX`
  column and in the `vertex` field of `--json`; it showed `-` and `null`,
  although the graph has a region for it. `ActionGraph.vertex_for` already
  returned the region; its documentation now says so.
- The phase view example in the Python API guide showed three transitions out
  of the drone's `Takeoff`; there are four since 0.11.0 (the fourth is the
  halted edge to the failsafe). A test now keeps that example in step.
- Live status: the tracker no longer flags a `guard` deviation for a run the
  graph allows, in one case a property test found. Inside a parallel region
  a branch can end on a check alone, with no status change; the tracker
  works that step out when the next action starts, and it judged it on the
  last answer of the condition, which another node may have asked again on a
  later tick. Example: a `ReactiveFallback` watching `C0` beside a
  `KeepRunningUntilFailure` over a `Parallel` whose second branch is `C0`.
  For the edges of a region, a guard term is now ruled out only when no
  answer seen since the run entered the region agrees with it. A check that
  never held is still a deviation. The graph and the reference interpreter
  were right; nothing changes outside regions.
- `beehave diff` no longer reports the count of a loop as a guard removed
  and added when only a node above the loop changed. Removing the
  `ForceSuccess` around the drone's survey printed
  `guard - [fewer than 3 attempts failed]` and
  `guard + [fewer than 3 attempts failed]` for the retry inside it: the
  count's key holds the loop's stable path, which had moved with its
  action. A check of a node that moved along with a moved action is now
  matched, when that is unambiguous.
- The graph hash was described as "the same for two trees with the same
  graph" without saying what "same" means. It is over the graph as printed
  and reads the order of the actions, of the edges and of the checks in a
  guard, so `<C0/><C1/>` and `<C1/><C0/>` have two hashes although
  `beehave diff` reports no change. The hash is unchanged; the wording in
  `beehave.hashing`, the Python API guide and the output formats guide now
  says this. `beehave diff` prints one line when it finds no change between
  two graphs whose hashes differ (`note: the graph hashes differ: …`, also
  in Markdown), and its JSON has `only_hash_differs`
  (`GraphDiff.only_hash_differs`). The exit code of `--exit-code` still
  follows `changed`.
- The HTML viewer no longer writes labels across the rail of halted
  transitions. The rail stood at a fixed distance from the boxes, and the
  labels of the arcs on the right ran through it and over its stubs: on the
  drone example with a phase open, "battery critical", "interrupted because
  battery not critical" and "battery too low for the survey". The rails now
  stand to the right of every arc label, a label moves down past a stub
  instead of sitting on it, and the reason of a rail is written to the right
  of all rails. The JavaScript API is unchanged; the page can be wider.
- A reactive node whose earlier child starts a `Parallel` that can end in
  the tick it starts is reported as approximated, as before, and now also
  when it is a `Parallel` in one of its branches that can end at once and
  take the outer one with it
  (`ReactiveFallback(Sequence(C, Parallel(A, Parallel(B, D))), E)`). Such a
  tree was drawn as exact, with halted edges a run does not follow. Found
  by running the tracker property test with 20,000 examples.
- Live status: an action halted by its region is no longer taken to follow
  a halted edge of its own. When a branch fails a region that one failure
  fails, the region halts what still runs; if a loop then starts the region
  again with an action that the halted one also has a halted edge to, the
  tracker took that edge, did not see the region start anew, and flagged the
  next branch ("Scan started while Go was still running"). A result that
  ends its region for certain is now remembered until the region is left.
  Found by running the tracker property test with 20,000 examples.
- A `Parallel` that a loop can start again without an action having run is
  reported as approximated: `RetryUntilSuccessful(Parallel(C, A))`, where a
  failing `C` fails the region before `A` starts and the retry starts it
  again. The graph of such a tree has a way round with no action on it
  (`Parallel --[failure]--> Parallel` through `branch failed`), which the
  walk's own rule calls a wait and not a transition; it was drawn as exact.
  A region whose first branch starts an action is unchanged. Found when a
  property test did not end: its graph follower went round that cycle for
  ever, and now stops with a message after 500 steps between two events.
- Version 2 documents were written by Beehave 0.5 to 0.10, not "0.5 to 0.9"
  as the 0.11.0 notes, the guides and `beehave.schema` said: 0.10.0 also
  writes `"version": 2`.
- `beehave lint`: `fall-through` and `safety-fall-through` see through
  parallel regions. In 0.11.0 they stopped at a region's boundary, so three
  gaps were not reported: a failure that enters a region
  (`Stop --[failure]--> Parallel`), a failed branch whose region then fails
  onto the nominal path, and a safety action whose failure the region
  tolerates because it needs more than one failed branch to fail (now a
  `safety-fall-through`: the region goes on "as if it had worked"). A tree
  with a `Parallel` can get findings it did not get before; none of the
  public trees or the examples does.
- `beehave lint`: `unhandled-safety-failure` is no longer silenced by a plain
  retry. A `RetryUntilSuccessful` over a safety action tries the same action
  again; when the last attempt fails the tree still ends with `FAILURE`, and
  the action is reported ("it is only tried again…") with the edge back and
  the exit as witnesses. `unhandled-failure` is unchanged: there a retried
  action still counts as handled.

## [0.11.0] - 2026-12-16

### Added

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
- Operator labels on the new parts of the graph: with `--labels operator` a
  halted transition reads `interrupted because battery critical`; a parallel
  region can have an entry under `ontology: actions:`, by the type of its
  node (`Parallel`, or a type listed under `nodes:` that behaves like one),
  and the ends of its branches are named after it. A `phase` on such an
  entry is reported (`ontology-region-phase`).
- The phase view of a graph with loops, halted transitions and regions: a
  loop inside a visit stays inside its box, a loop back to an earlier phase
  is an edge back, a halted transition between two boxes is an edge with the
  outcome `halted`. Text, Mermaid and DOT draw the halted edges that reach
  one box for one reason as one arrow with several sources, so a failsafe is
  one line. A region whose actions share a phase is inside that visit
  (`Phase.regions`); one that runs several phases at once is a box of its
  own (`PhaseView.regions`, the info `phase-region-split`). `PhaseEdge` has
  `branch`.
- The viewer draws halted transitions (a thick arc with its reason; one rail
  when several boxes are halted for the same reason), loops (a dotted arc
  marked ↻) and parallel regions (a dashed frame inside an open phase), and
  says "if halted because battery critical → …", "on failure, while fewer
  than 3 attempts failed → again" and "starts branch 1 → …".
- Live status follows halts, retries and parallel regions. An action that
  goes from RUNNING to IDLE follows its `halted` edge, whether the runtime
  starts the next action before or after the halt; a retry follows the edge
  back; actions that run side by side are in a region
  (`Tracker.active_regions`). `next_actions` lists halted edges:
  `if halted because IsBatteryCritical -> LandNow`. A new example trace,
  `examples/aerial/traces/failsafe.jsonl`, shows a halt in flight.
- `beehave schema --document-version 2` and `beehave.json_schema(version=2)`
  give the schema of the documents Beehave 0.5 to 0.10 wrote.

### Changed

- **Breaking:** the graph of a tree with a loop, a reactive node or a
  `Parallel` changed: it has edges back, `halted` edges and regions. The
  graph hash stays form 2; it covers regions and branches only where a
  graph has them, so a graph without them hashes as before.
- **Breaking:** the JSON document is `beehave.action-graph` **version 3**,
  with a new schema, `action-graph-3.json`. Nodes have `region`, edges have
  `branch`, there is a `regions` list, an edge's `outcome` can be `halted`
  (and is now an open list), a node's `kind` can be `parallel`,
  `branch_success` or `branch_failure`, and the edges can form cycles. The
  phase view has `halted` edges, `branch`, and `regions`. The schema of
  version 2 stays shipped and published for the documents Beehave 0.5 to 0.10
  wrote: `beehave schema --document-version 2`,
  `beehave.json_schema(version=2)`.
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
- **Breaking:** a parallel region's vertex is `r1`, `r2`… (the ends of its
  branches `r1_success`, `r1_failure`). `p1`, `p2`… are the phase visits of
  the same document.
- **Breaking:** phase visits are no longer joined by halted transitions. On
  the examples the visits are the ones of 0.9.0; a tree where an action of a
  phase is only reached by a halt from the same phase gets one more visit.
- Live status: a step around a loop, a reactive node or a `Parallel` that
  the walk draws is followed, or flagged `unexplained` when it is still not
  an edge. Such steps were `known-approximation` before; that class is now
  only given where the walk still reports a node. The decoded status event
  and the wire format (BAS version 1) are unchanged.
- Live status: when a run shows a check several times, the last result
  counts (it was the first): a tree that waits, or watches a running action,
  checks again on every tick.
- The example traces were recorded again: the graph hash of the drone
  example changed with its graph.
- `beehave lint` reads graphs with loops, halted transitions and regions. A
  halted transition is not a failure and not part of the nominal path; a
  failure that is tried again (an edge back) is not an unhandled failure, so
  a retried action is no longer listed by `unhandled-failure`; a tree that
  can go round a loop with no count is "written to run forever" for
  `unreachable-end`; a failure that ends a branch of a region is unhandled
  only when one failed branch fails the region and the region's failure ends
  the tree. Findings on reactive nodes, loops and `Parallel` that are drawn
  exactly are no longer "under approximation": the drone example's
  `LandNow` gap is asserted.
- `beehave diff` reports halted transitions, edges that start a branch
  (`branch 1`) and parallel regions (matched by path, like actions).

## [0.10.0] - 2026-12-16

### Added

- Gap report: `beehave lint` and `beehave.find_gaps(graph, tree)` report what
  a reviewer would want to be told about a tree. Tree rules: a failure hidden
  by `ForceSuccess` or `Inverter` (`masked-failure`), a child that can never
  run (`dead-branch`), a condition checked twice in a row (`repeated-check`).
  Graph rules: failures nothing handles (`unhandled-failure`, one finding per
  tree), actions and a `SUCCESS` end no path reaches (`unreachable-action`,
  `unreachable-end`), and a failed action that starts another branch of the
  nominal path (`fall-through`): the drone example's `LandNow → Arm`. Every
  finding names its node by stable path and source location and lists its
  witness edges; one that rests on an approximated node says "under
  approximation". Text, Markdown and JSON (schema `beehave.gap-report`), and
  `--exit-code` with `--fail-on` for CI. The findings are the same with
  simplified guards and with `--raw-guards`; the witness edges are the ones
  `beehave graph` prints with the same flags
  ([ADR 0020](docs/design/adr/0020-gap-report-and-lint-rules.md)).
- `beehave lint --labels operator` (and `GapReport.to_text(labels=...)`,
  `to_markdown(labels=...)`) writes the witness edges with the operator
  labels of the ontology. A finding always names its node the way the tree
  does and gives its stable path, an ontology changes no finding, and the
  JSON report has both names (`operator_label`).
- Safety actions: `safety: actions:` in `beehave.yaml` tags the actions the
  robot relies on to stay safe. For them, a failure followed by the nominal
  path or by `SUCCESS` is an error (`safety-fall-through`), and one with
  nothing else tried is a warning (`unhandled-safety-failure`). A safety
  action that `conditions`, `bookkeeping`, `nodes` or `ontology.conditions`
  says is not an action is a config error that names both sections.
- A rule registry (`beehave.RULES`): every lint rule has a stable ID
  (`BH101`…), a name, a default severity, a short and a long description and
  a help link. `lint:` in `beehave.yaml` turns a rule off or changes its
  severity, by ID or by name.
- `beehave.Severity` is exported.

## [0.9.0] - 2026-12-16

### Added

- Live status: `beehave.live` follows a running tree as actions. `Tracker`
  takes node status changes, named by BT.CPP v4 UID, depth-first index,
  stable path, BT.CPP runtime path or (as a fallback, with ambiguity
  reported) by name, and keeps the actions that run, the last one that
  finished, the terminal, and for each running action what can run next:
  its outgoing edges with their guards as formulas
  (`on failure -> FlyHome if battery low or not GPS OK`), with operator
  labels when the ontology has them. Each change is one status event,
  `{"action": "a4", "status": "running"}` or `{"terminal": "SUCCESS"}`.
  Beehave ships no transport: you feed the tracker and carry its output.
- Conformance: a step of a run that is not an edge of the graph is reported
  as it happened and flagged as a deviation, classified `known-approximation`
  (a node the walk approximated accounts for it), `different-tree` or
  `unexplained`. Beehave never guesses a position in the graph. Guards are
  checked against the condition results the run reported: a step is flagged
  only when they rule out every alternative of its guard, a result is read at
  the number of blackboard writes before it (`Condition.epoch`), and the
  verdict is the same on the simplified graph and with `--raw-guards`.
- The Beehave Action Status wire format, version 1 (`Encoder`, `Decoder`):
  a HELLO frame with 8 bytes of the graph hash, then 3 bytes per change for
  graphs of up to 31 actions, with a sequence number to detect lost frames
  and a STATE frame to recover from them. Specified field by field in the
  docs, for implementations in other languages.
- Trace lines: a versioned JSON Lines format for recorded runs, one node
  status change per line. `beehave replay TREE --trace run.jsonl` follows a
  trace on the graph and prints the timeline
  (`START -> Arm ok -> TakeOff FAILED -> FAILURE`) with the next actions,
  the status events (`-f events`) or the frames with their byte total
  (`-f frames`, `-f binary`); `--exit-code` exits with 3 on a step that is
  not a known approximation; `--raw-guards` follows the run on the walk's
  graph.
- Example traces under `examples/aerial/traces/` and
  `examples/mobile/traces/`.
- Python: `Diagnostic.path`, the stable path of the node a diagnostic of the
  walk is about. It is not in the JSON output.

### Changed

- Nothing released before changes incompatibly. One commit of this release is
  marked as a breaking change: `NextAction.guard` and
  `NextAction.operator_guard` are the formula as text instead of a tuple of
  terms, also in `NextAction.to_dict()`. It reshaped `beehave.live` while it
  was being written, and 0.9.0 is the first release that has `beehave.live`.

## [0.8.0] - 2026-12-16

### Added

- JSON Schema: the document `beehave graph -f json` writes is described by a
  published schema (draft-07). `beehave schema` prints it,
  `beehave.json_schema()` returns it, it ships in the package
  (`beehave/schemas/action-graph-2.json`) and the docs site serves it at its
  `$id`. It describes version 2 of the document: a guard as a list of
  alternatives of terms, `epoch`, `guards`, `operator`, `operator_label`,
  `text` and `phase_view`, all required. There is no schema for version 1,
  which was never published with one. `version` in the document is the major
  version: within one version fields are only added, and readers must ignore
  the ones they do not know. Every example and public tree is checked against
  the schema in the tests, with simplified and with raw guards; Beehave gains
  no dependency.
- Phase view: `beehave graph --view phases` (and `view="phases"` on `to_text`,
  `to_mermaid` and `to_dot`) collapses the action graph into the task phases
  of the ontology: `Transit --[failure]--> Return`. A box is a phase *visit*:
  actions of one phase linked by transitions inside it, so a phase reached at
  two places gives `Land#1` and `Land#2`. Transitions with the same ends and
  outcome are merged into one arrow. Its guard is a formula like a
  transition's (`success and (DoorOpen or HasKey)`): the guards one action
  has into the target box are merged and simplified, and when the actions
  the arrow leaves from require different things it keeps only what they all
  require and ends with `and ...`. It never names a condition that does not
  hold on a transition it stands for. `--raw-guards` gives the same phase
  view over the raw edges. Actions without a phase stay as themselves and
  are reported once (`phase-unphased`). Without an ontology or without phases
  the command says what to add
  ([ADR 0018](docs/design/adr/0018-phase-view-schema-and-viewer.md)).
- JSON: `phase_view` holds that view (`order`, `nodes`, `edges`, `unphased`),
  each phase listing its actions and each edge its `guard` (alternatives of
  terms, like `edges[].guard`), whether that is the whole condition
  (`exact`) and the `transitions` it stands for; `null` when no action has a
  phase. It is part of version 2 and does not bump it.
- Viewer: `beehave graph -f html` (and `beehave.to_html(graph)`) writes one
  self-contained HTML page that draws the phase view: no build step, no
  framework, no network request. A phase opens into its actions, with guards
  on the arcs, written as formulas (`door open or (has key and not locked)`),
  and a button switches between operator labels and node names.
  A host page drives it live through `window.beehaveViewer`:
  `setStatus({action, status})`, `setTerminal("SUCCESS" | "FAILURE" | null)`
  and `reset()`, or the same events as JSON lines through `receive(text)` and
  `window.postMessage`, so it works in an `<iframe>`. The running action, its
  phase and its ways out are highlighted ("on failure, if battery low →
  Flying home"), and the path taken stays marked. Strings from the tree are
  only ever written as text.
- JSON: every guard term (`edges[].guard[][]`) has `text`, the term as the
  text output shows it (`not IsBatteryOK`).
- Python: `beehave.phase_view`, `require_phase_view`, `PhaseView`, `Phase`,
  `PhaseEdge`, `View` and `to_html`; `Analysis.phase_view` and
  `ActionGraph.phases`.

### Changed

- Nothing released before changes incompatibly. Two commits of this release
  are marked as breaking changes: `PhaseEdge.guard` became a `beehave.Guard`
  (and `PhaseEdge.exact` now says whether that guard is the whole condition),
  and `beehave schema`, `beehave.json_schema()` and the schema's `$id` give
  `action-graph-2.json` instead of a draft `action-graph-1.json`. Both
  reshaped the phase view and the schema while they were being written, and
  0.8.0 is the first release that has either.

## [0.7.0] - 2026-12-16

### Added

- Operator labels: `ontology:` in `beehave.yaml` says what each node means to
  an operator. Actions get a label, a task phase and the free tags `kind` and
  `target`; conditions get a label for each polarity (`battery OK` /
  `battery low`). Labels can use ports (`"Flying to {waypoint}"`, with
  `{port|fallback}`), and `in:` gives a node another meaning inside a
  subtree. `beehave graph --labels operator` (and `labels="operator"` on
  `to_text`, `to_mermaid` and `to_dot`) shows them; the default output is
  unchanged. A simplified guard is written as the same formula in the
  operator's words (`failure and (battery low or not GPS OK)`), and
  `--labels operator` works with `--raw-guards`
  ([ADR 0017](docs/design/adr/0017-operator-labels-from-an-ontology.md)).
- JSON: every action has `operator` (`label`, `phase`, `kind`, `target`) and
  every guard term (`edges[].guard[][]`, in every alternative) has
  `operator_label`, next to the tree's own names. Both are `null` without an
  ontology. They are part of schema version 2 and do not bump it.
- `beehave stats` reports how many actions and conditions the ontology
  labels and which node types it does not (`ontology` in `--json`).
- New diagnostics: `ontology-unused` (info), `ontology-kind-mismatch` and
  `ontology-missing-port`.
- Python: `beehave.Ontology`, `OntologyEntry`, `OntologyCoverage`, `Operator`,
  `Labels` and `apply_ontology`; `Vertex.operator`, `Condition.operator_label`,
  `Literal.operator_label`, `Analysis.ontology` and `Stats.ontology`;
  `Guard.format(text)` writes a guard's formula with each literal in the
  caller's words.

The graph hash, graph equality and `beehave diff` ignore operator labels, so
none of them changes when a config gains an ontology.

## [0.6.0] - 2026-12-16

### Added

- Docs: a research note on checking temporal safety rules, with or without a
  model checker (`docs/research/ltl-model-checking.md`), and its prototype
  under `experiments/ltl`. Nothing changes in the package.

## [0.5.0] - 2026-12-16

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

### Fixed

- An `<include ros_pkg=...>` whose package directory is relative (for example
  `packages: {my_pkg: .}` in `beehave.yaml`) is found again from a tree in a
  subfolder. The package path was resolved a second time from the including
  file's folder, so the include was reported as missing.

## [0.4.0] - 2026-11-13

### Added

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

[Unreleased]: https://github.com/guilyx/beehave/compare/v0.12.0...HEAD
[0.12.0]: https://github.com/guilyx/beehave/compare/v0.11.2...v0.12.0
[0.11.2]: https://github.com/guilyx/beehave/compare/v0.11.1...v0.11.2
[0.11.1]: https://github.com/guilyx/beehave/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/guilyx/beehave/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/guilyx/beehave/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/guilyx/beehave/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/guilyx/beehave/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/guilyx/beehave/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/guilyx/beehave/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/guilyx/beehave/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/guilyx/beehave/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/guilyx/beehave/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/guilyx/beehave/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/guilyx/beehave/releases/tag/v0.1.0
