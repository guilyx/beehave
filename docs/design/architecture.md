# Architecture

Beehave is a pipeline. A tree goes in, an action graph comes out. Every step
has one job and one input type, so each can be tested and replaced on its own.

```mermaid
flowchart LR
    xml[/"BT.CPP XML<br/>v3 or v4"/] --> parse
    py[/"py_trees tree<br/>(live objects)"/] --> adapt["1. Adapt"]
    parse["1. Parse"] --> model[("Tree model<br/>Document")]
    adapt --> model
    model --> flatten["2. Flatten"]
    flatten --> flat[("FlatTree")]
    flat --> walk["3. Walk"]
    walk --> graph[("ActionGraph")]
    graph --> simplify["4. Simplify"]
    simplify --> simple[("ActionGraph<br/>simplified guards")]
    simple --> render["5. Render"]
    render --> out[/"text · Mermaid · DOT · JSON · HTML"/]
    simple --> readers["Stats · Lint · Diff · Ids<br/>Phase view · Live status"]
```

The pipeline has five steps: parse (or adapt, for py_trees), flatten, walk,
simplify, render. `--raw-guards` skips simplify and renders the walk's graph.

Everything else reads what the pipeline built and changes nothing in it:
the metrics, the lint rules, the diff of two graphs, the node ids, the phase
view and live status all take the action graph (and, for some, the flattened
tree) as their reference.

## The steps

| Step | Module | Input | Output | Job |
| --- | --- | --- | --- | --- |
| Parse | `beehave.parsers` | XML files | `Document` | Detect the BT.CPP version, read every tree, classify every node, check structure. |
| Adapt | `beehave.parsers.pytrees` | a py_trees root | `Document` | Read a live py_trees tree without running it. |
| Flatten | `beehave.flatten` | `Document` | `FlatTree` | Inline every subtree, apply port remapping. |
| Walk | `beehave.walk` | `FlatTree` | `ActionGraph` | For each action: what runs next on success, on failure, and under which guard. |
| Simplify | `beehave.simplify` | `ActionGraph` | `ActionGraph` | Merge the edges between two vertices and minimise their guard (`beehave.logic`). |
| Label | `beehave.ontology` | `ActionGraph` + `FlatTree` + `Ontology` | `ActionGraph` | Add operator labels, phases and tags from the config. Optional; changes no name, edge or hash. |
| Collapse | `beehave.phases` | `ActionGraph` | `PhaseView` | Group the actions into phase visits and merge the transitions between them; the guards one action has into a box are merged with the minimiser of Simplify. Optional; needs phases from the ontology. Works on the simplified graph and on the raw one. |
| Render | `beehave.render` | `ActionGraph` | `str` | Text, Mermaid, Graphviz DOT, JSON, HTML. Each takes the action graph or its phase view. |
| Stats | `beehave.stats` | `FlatTree` + `ActionGraph` | `Stats` | Size, reduction, longest guard, breakage. |
| Lint | `beehave.gaps`, `beehave.rules` | `ActionGraph` + `FlatTree` | `GapReport` | The gap report: unhandled failures, dead branches, fall-throughs, each finding under a rule with a stable ID. |
| Diff | `beehave.diff` | two `ActionGraph`s | `GraphDiff` | What changed between two trees, with actions matched by stable path. |
| Ids | `beehave.ids` | `FlatTree` | `NodeRef`, `RuntimeNode` | A stable path for every node, and the ids a runtime gives it (BT.CPP v4 UIDs, depth-first indices). |
| Hash | `beehave.hashing` | `ActionGraph` or `FlatTree` | `str` | Content hashes that name the graph and the inlined tree. |
| Track | `beehave.live` | `ActionGraph` + node status changes | status events, frames | Follow a run as actions; pack the changes for a slow link. No transport. |

`beehave.analyze()` runs parse, flatten, walk and simplify in one call (and
labels the graph when the config has an ontology), and
`beehave.analyze_py_trees()` does the same from a py_trees tree. The CLI
(`beehave graph | stats | ids | diff | replay | lint | trees | schema | mcp`)
is a thin layer over those functions: `graph` renders, `stats`, `ids`, `diff` and
`lint` print what the rows above compute, `replay` runs a recorded trace
through Track, `trees` lists what Parse found, and `schema` prints the JSON
Schema of the JSON output. `mcp` serves `graph`, `lint`, `diff` and `trees` to a
coding assistant over the Model Context Protocol, reading one folder only.

## One internal model, many parsers

The model (`beehave.model`) does not know about XML or about BT.CPP. A node
has:

- a **kind**: control, decorator, condition, action or subtree;
- a **semantics**: what it does, independent of what a library calls it.
  `SequenceStar` (v3) and `SequenceWithMemory` (v4) are both
  `SEQUENCE_WITH_MEMORY`;
- its **type** as written, its optional **name**, its **ports**, its
  **children**, and where it was read from.

For BT.CPP v4, a node also carries its pre- and post-condition **scripts**
(`_skipIf`, `_onSuccess`…), which are not ports.

Adding a format means writing a parser that produces this model. Flatten,
walk and render do not change. That is how BT.CPP v4 and py_trees were added.
See [ADR 0002](adr/0002-one-model-many-parsers.md) and
[the formats guide](../guide/formats.md).

## Parse

`beehave.parsers.detect` tells which BT.CPP version a set of files is
written in, from `BTCPP_format` or from v4-only constructs, and hands them to
`btcpp_v3` or `btcpp_v4`. Both are dialects of one loader
(`beehave.parsers._btcpp`): it reads one or more files or folders, follows
`<include>` tags (finding `ros_pkg` packages with `beehave.parsers.ros`), and
reads `<TreeNodesModel>`. A dialect only says what differs: the
built-in nodes, the subtree syntax, which attributes are scripts, and which
definition of a duplicate tree wins. The loader uses expat directly so every
node keeps its line number, and it refuses any `DOCTYPE`, which rules out
entity expansion attacks.

`beehave.parsers.pytrees` reads a live py_trees tree instead. It classifies
each object by the class that owns its tick logic, and never calls user code.
Importing the module that builds the tree is a separate, explicit step
([ADR 0010](adr/0010-py-trees-live-trees.md)).

A user-defined node is classified by the strongest signal available:

1. the project config (`conditions:` / `actions:` in `beehave.yaml`);
2. the explicit XML form (`<Condition ID="X"/>`);
3. the `<TreeNodesModel>` declaration;
4. its shape: no child is an action, one child a decorator, more a control.

The config wins because it is the only place to fix "conditions in
disguise": nodes registered as actions that only check something.

## Flatten

Every `SubTree` / `SubTreePlus` (v3) or `SubTree` (v4) becomes a subtree node
whose single child is the inlined body. Port values inside the body are rewritten through the
reference's remapping, so a node deep inside nested subtrees shows the
blackboard key it really reads. Keys that are not remapped are private to the
subtree instance and are shown as `{Subtree/key}`.

## Walk

The walk is a continuation-passing compilation. Its rules, and what it does
with each node type, are in [The walk and node support](walk.md); the
decision is [ADR 0003](adr/0003-continuation-passing-walk.md). In short: compile each node
with "where to go on success" and "where to go on failure", and return "what
runs first". Actions become vertices, conditions become branch points, and
branch points are expanded into guards on the edges. For BT.CPP v4 a third
continuation says where to go when a node is skipped
([ADR 0009](adr/0009-bt-cpp-v4-skipped.md)).

A loop is a continuation that points back to its child, so the graph can have
cycles. A reactive node gives the actions below it a third way to end,
*halted*, and a `Parallel` is a region whose branches run at the same time
([ADR 0021](adr/0021-loops-halted-edges-and-parallel-regions.md)).

What a condition node checks, and which nodes count as a blackboard write,
is said once, in `beehave.conditions`: the ontology and the live tracker ask
there too, so they name a check the way the walk does.

Nodes the walk cannot model exactly are walked with a documented
approximation and reported as diagnostics
([ADR 0004](adr/0004-approximate-and-report.md)).

## Simplify

The walk gives one edge per way through the tree, its guard a conjunction of
the checks made on that way. Simplify groups the edges by source, outcome and
target, takes the disjunction of each group's guards and minimises it: a
small binary decision diagram, read back as an irredundant sum of prime
implicants. Standard library only
([ADR 0005](adr/0005-python-minimal-dependencies.md)).

It never decides what one check is. That is the walk's job: a check is a
condition key at an *epoch*, the number of blackboard writes before it, so
two scripts, two node-bound checks, and one condition before and after a
write are different atoms. Over those atoms the simplified guard has the
truth table of the raw ones, which a property test checks, and the reference
interpreter is run against both graphs. A group over more than 16 atoms is
left as it is and reported ([ADR 0016](adr/0016-simplified-guards.md)).

## Render

Renderers are pure functions of the graph. They are deterministic, so the same
tree always gives the same bytes. That lets teams commit graphs next to trees
and review the diff in a pull request.

- **Text**: `A --[failure and not BatteryOK]--> B`, one transition per line.
- **Mermaid**: renders on GitHub, GitLab and in these docs.
- **DOT**: for Graphviz, large graphs and image export.
- **JSON**: a versioned document (`beehave.action-graph`, version 3) for
  other tools. It is described by a published JSON Schema
  (`beehave.schema`, `beehave schema`), and carries the phase view next to
  the action graph.
- **HTML**: one self-contained page that embeds that document and draws its
  phase view. It takes status events from a host page; it has no build step
  and makes no network request (`beehave/viewer/`).

Failure edges are always dashed and halted edges thick, so the graph still
reads in greyscale and for colour-blind readers. A parallel region is drawn as
a frame around its actions.

How a vertex, a guard and a transition are worded is in one module,
`beehave.render.labels`, which is public: the gap report, the replay and the
live tracker write with it too, so an edge reads the same everywhere.

Text, Mermaid and DOT show the tree's names, or the operator labels of the
project's ontology with `labels="operator"`. The labels are an annotation on
the graph, outside its hash; JSON always carries both. `analyze()` labels the
graph after simplifying it, and a guard is written as the same formula either
way, each term in its own words
([ADR 0017](adr/0017-operator-labels-from-an-ontology.md)).

With `view="phases"` the same three renderers draw the phase view instead:
one box per phase visit, computed from the annotated graph by
`beehave.phase_view`
([ADR 0018](adr/0018-phase-view-schema-and-viewer.md),
[Operator view](operator-view.md)).

## Live status

`beehave.live` uses the graph as a reference model for a run. `Tracker` is
fed node status changes, named by the ids of `beehave.ids`, and keeps the
action-level state: what runs, what finished, the terminal, the next actions.
Each change is a status event. `Encoder` and `Decoder` carry those events in
a versioned wire format, and `replay` runs a recorded trace through the
tracker. All three are pure: the package has no clock, thread or socket, and
no dependency. A step of the run that is not an edge of the graph is flagged
and classified from the diagnostics, which is why a diagnostic of the walk
records the stable path of its node
([ADR 0019](adr/0019-live-status-without-a-transport.md),
[Live status](../guide/live-status.md)).

## Errors and diagnostics

- **Errors** (`beehave.BeehaveError` and subclasses) stop the analysis: the
  input is malformed, a subtree is missing, the format is unsupported. Every
  error carries a `file:line` location when one is known.
- **Diagnostics** do not stop the analysis: an approximated node, an
  include that cannot be followed. They travel with the graph and are printed
  on stderr by the CLI.

## Dependencies

The core needs only the standard library plus PyYAML (for the config file).
See [ADR 0005](adr/0005-python-minimal-dependencies.md).

## Extension points

| You want to… | Touch |
| --- | --- |
| Support a new built-in node | `BUILTINS` in the parser, a `Semantics` member, a rule in `walk.py`, tests, and a row in [the node support table](walk.md#node-support). |
| Support a new tree format | A new module in `beehave/parsers/` producing a `Document`. |
| Add an output format | A new module in `beehave/render/` and an entry in `FORMATS`. |
| Add a field to the JSON | `beehave/render/json.py` and `beehave/schemas/action-graph-3.json` (and its copy in `docs/schema/`); the tests refuse a field the schema does not describe. Only add: see the compatibility promise in [ADR 0018](adr/0018-phase-view-schema-and-viewer.md). |
| Add a metric | `beehave/stats.py`. |
| Add a lint rule | A `Rule` in `beehave/rules.py` (a new ID, never a reused one), a check in `beehave/gaps.py`, tests, and a run on the public trees ([results](gap-report-results.md)). |
| Feed live status from a runtime | Nothing in Beehave: call `beehave.live.Tracker.feed` from your adapter, or write trace lines. |
