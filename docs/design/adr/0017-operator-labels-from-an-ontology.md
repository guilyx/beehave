# 0017. Keep operator labels as an annotation on the graph, read from an ontology in the config

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

A graph names its actions and checks the way the tree does: `ComputePathToPose`,
`not IsBatteryOK`. That is the right name for the engineer who greps the XML,
and the wrong one for an operator, who wants "Planning a route" and "battery
low". Only the project knows what its nodes mean, which mission phase an
action belongs to, and what it acts on (roadmap, Phase 3).

The names in the graph are also identifiers. The graph hash covers every
vertex label ([ADR 0012](0012-graph-and-tree-hashes.md)), `beehave diff`
compares them ([ADR 0015](0015-graph-diff-by-path.md)), and graphs are
committed and compared in CI. One `beehave.yaml` serves every tree of a
project, in several formats, so most of its entries match nothing in any one
tree, and a port that one tree sets may be left to its default in another.

## Decision

- `beehave.yaml` gets `ontology:`, with `actions`, `conditions` and an
  optional `phases` list. An action entry gives a `label`, a `phase`, and the
  free tags `kind` and `target`; a condition entry gives a `label` and,
  optionally, a `negated` label for when the check does not hold. A plain
  string is the short form for a label. Entries are keyed by node type, like
  `conditions` and `bookkeeping`; `in:` holds overrides by subtree ID, and the
  innermost subtree wins.
- Labels and `target` are templates: `{port}` is the port's value after
  subtree remapping (a blackboard reference `{key}` reads `key`),
  `{port|text}` falls back to `text`, and `{{` is a literal brace. When a
  port without a fallback is missing, the label is dropped, the node keeps
  its own name, and a warning says so (`ontology-missing-port`): a half-filled
  label is worse than none ([ADR 0004](0004-approximate-and-report.md)).
- The ontology is applied after the walk, by `beehave.apply_ontology`. It
  only adds data: `Vertex.operator` (label, phase, kind, target) and
  `Condition.operator_label` / `operator_negated_label`. `label`, `type`, ids
  and guard keys are untouched. A guard term is labelled only when it is the
  check of a condition node, never a script attached to one.
- Guards are formulas with several alternatives
  ([ADR 0016](0016-simplified-guards.md)). Every literal of every alternative
  is labelled, and the shape of a guard, its keys and its epochs are left
  alone. A label belongs to the check a node makes, not to an epoch: one
  condition read before and after a blackboard write stays two checks and
  gets one label. `beehave.analyze` simplifies first and labels after;
  `simplify_guards` carries the annotation along, so the other order gives the
  same graph, and raw guards (`--raw-guards`) are labelled the same way.
  With `labels="operator"` a renderer writes the same formula, each term in
  the operator's words: `failure and (battery low or not GPS OK)`.
- The annotation is presentation. It is left out of the graph hash, of
  equality between graphs, and of `beehave diff`. JSON always carries both
  names. Text, Mermaid and DOT show the tree's names unless asked:
  `beehave graph --labels operator`, or `to_text(graph, labels="operator")`.
  The default stays `node`, so adding an ontology to a config never changes
  output that is committed or compared, and the default view stays the one
  that can be matched against the tree. A node without a label falls back to
  its own name.
- Phases are data only: stored on the vertex and written to JSON. When
  `phases` is given, a phase outside the list is a config error.
- Config mistakes are errors: unknown keys, wrong types, a malformed
  template, a label for a node that is listed as bookkeeping or under
  `nodes`, an action entry for a listed condition. What depends on the tree is
  a diagnostic: entries that match no node (`ontology-unused`, one info line),
  an action entry whose node is a condition in this tree, or the reverse
  (`ontology-kind-mismatch`). `beehave stats` reports how many actions and
  conditions have a label, and which types do not.

## Consequences

- Nothing that reads names breaks: hashes, diffs, snapshots and the JSON
  fields that exist today are the same with and without an ontology. A viewer
  can switch between the two names without asking Beehave again.
- Operator labels are not checked against anything: a wrong label is a wrong
  sentence on a correct arrow. The node name is always one flag away.
- When two edges are merged, a check they share is kept once, with the node
  of the first edge that makes it, so its label is the one that node gets.
  Two nodes of one type that read differently in two subtrees (`in:`) and
  make the same check show the first one's label on the merged edge.
- Two graphs that differ only in labels compare equal and share a hash. A
  tool that caches rendered operator views must key on the config as well.
- `beehave diff` does not report label changes. Both sides are read with one
  config, so a label can only differ when a port or a subtree does, and that
  is already reported.
- For py_trees, entries match a behaviour's class name only, not its base
  classes or its qualified name, because the model keeps one type per node.
  Matching by stable path was left out; `in:` covers the case that came up,
  the same action reading differently in two subtrees.
- The collapsed phase view, and anything that needs phases to be ordered or
  complete, is a later decision; `phases` already records the order.
