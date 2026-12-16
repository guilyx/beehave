# Architecture decision records

An ADR records one decision: the context, what we chose, and what follows from
it. They are short, numbered, and never deleted. A decision that changes gets a
new ADR that supersedes the old one.

| ADR | Title | Status |
| --- | --- | --- |
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-one-model-many-parsers.md) | One internal model, many parsers | Accepted |
| [0003](0003-continuation-passing-walk.md) | A continuation-passing walk | Accepted |
| [0004](0004-approximate-and-report.md) | Approximate, and always report it | Accepted |
| [0005](0005-python-minimal-dependencies.md) | Python, with minimal dependencies | Accepted |
| [0006](0006-distribution-name.md) | Publish as `beehave-bt` | Accepted |
| [0007](0007-test-driven-with-a-reference-interpreter.md) | Test-driven, with a reference interpreter | Accepted |
| [0008](0008-formats-track.md) | Grow formats on their own track | Accepted |
| [0009](0009-bt-cpp-v4-skipped.md) | Read BT.CPP v4 with a third continuation for SKIPPED | Accepted |
| [0010](0010-py-trees-live-trees.md) | Read py_trees trees live, and import user code only on request | Accepted |
| [0011](0011-node-paths-and-runtime-ids.md) | Name nodes by a stable path, and compute runtime ids from the tree | Accepted |
| [0012](0012-graph-and-tree-hashes.md) | Hash the action graph and the inlined tree separately | Accepted |
| [0013](0013-presets.md) | Let the config give a custom node a preset | Accepted |
| [0014](0014-bookkeeping-actions.md) | Leave bookkeeping actions out of the graph, and keep their results as guards | Accepted |
| [0015](0015-graph-diff-by-path.md) | Diff action graphs by stable path, and pair moved actions | Accepted |
| [0016](0016-simplified-guards.md) | Simplify guards after the walk, by default, over the checks the walk tells apart | Accepted |
| [0017](0017-operator-labels-from-an-ontology.md) | Keep operator labels as an annotation on the graph, read from an ontology in the config | Accepted |
| [0018](0018-phase-view-schema-and-viewer.md) | Collapse the graph into phase visits, publish the JSON as a schema, and ship a static viewer | Accepted |
| [0019](0019-live-status-without-a-transport.md) | Track live action status in a pure library, define a wire format, and ship no transport | Accepted |
| [0020](0020-gap-report-and-lint-rules.md) | Find gaps with lint rules, and keep the noise low | Accepted |
| [0021](0021-loops-halted-edges-and-parallel-regions.md) | Draw loops, halted actions and parallel regions | Accepted |

To propose a decision, copy [the template](template.md), take the next number,
and open a pull request. Discussion happens on the pull request.
