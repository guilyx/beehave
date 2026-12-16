# 0018. Collapse the graph into phase visits, publish the JSON as a schema, and ship a static viewer

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

An operator watching a robot asks three questions: where is it in the
mission, what is it doing, and what happens next if this fails. The action
graph answers the last two, but it is still an engineer's picture: ten to
forty boxes named after tree nodes. The ontology
([ADR 0017](0017-operator-labels-from-an-ontology.md)) already gives each
action a label and a task phase; phases were data only.

A ground-control (C2) UI wants to draw the mission once, before it starts,
and then move a highlight as the robot reports what it is doing. It is
written by another team, in another language, and it needs a contract it can
test against, not a description in prose. Roadmap items: Phase 3 (phase view,
JSON export), FD4 (JSON Schema), IN17 (embeddable viewer). The live link
itself is RT7 and RT8 and is not decided here.

Forces:

- A wrong arrow is worse than no graph
  ([ADR 0004](0004-approximate-and-report.md)). Collapsing actions into
  phases must not invent a path the tree cannot take.
- The core depends on the standard library and PyYAML only
  ([ADR 0005](0005-python-minimal-dependencies.md)).
- Hashes and committed outputs must not move when a config gains phases
  ([ADR 0012](0012-graph-and-tree-hashes.md), ADR 0017).
- A ground station is often offline, and its screen is crowded.
- The strings of a tree (node names, port values, labels) are untrusted
  input: a tree file may come from anywhere.

## Decision

### A box is a phase visit, not a phase name

The phase view has one box per **phase visit**: a group of actions that have
the same phase and are linked to each other by transitions that stay inside
that phase (the connected parts of the same-phase subgraph). A phase that the
mission reaches at two separate places is two boxes. In the drone example,
`Land` is entered once by the emergency landing at the very start and once
at the end of the mission: two visits, `Land#1` and `Land#2`.

One box per phase name was rejected. It would merge those two places, and
the view would then show `Land --failure--> Takeoff` next to
`Land --success--> SUCCESS`: a reader concludes that a failed final landing
leads to a new take-off, which the tree cannot do. With visits, every arrow
of the phase view is backed by at least one transition between the same two
groups of actions, and a robot is in exactly one box at a time. A UI that
still wants one row per phase name can group visits by their `phase`.

- Visits are ordered like the mission: by the position of their phase in the
  ontology's `phases` list, then by their first action in document order.
  Phases that the list does not name come after, in order of first use. They
  are numbered `p1`, `p2`… in that order. Like `a1`, `a2`…, these are display
  ids: they change when the tree or the list changes.
- **Actions without a phase stay in the view as themselves**, one box each,
  placed after the phase of the action before them. Hiding them would drop
  transitions, and one shared "other" box would join unrelated places. They
  are listed in `unphased` and reported once (`phase-unphased`, a warning).
  When no action has a phase there is no phase view, and commands that need
  one say what to add to the config.
- **Edges.** Each transition between two different boxes gives a phase edge;
  transitions inside a box are the box's own detail. Transitions with the
  same source box, target box and outcome are merged into one edge. Its guard
  is the part every merged transition shares; `exact` says whether that is
  the whole guard of each of them, and `transitions` lists them (indexes into
  the graph's edges), so a UI can expand an edge like it expands a box. The
  outcome of a phase edge is the outcome of the action the phase was left
  from, not a verdict on the phase. So two edges may leave one box with the
  same words (`Pick --[success]--> Place` after the lift,
  `Pick --[success]--> Abort` after a safe release); the renderers then name
  the action each one leaves from (`LiftObject: success`). No guard is
  simplified here; that stays with Phase 2.
- `START`, `SUCCESS`, `FAILURE` and `SKIPPED` are kept as they are.
- The view is hierarchical: phase visit → its actions → the action graph. It
  is computed from the annotated graph by `beehave.phase_view(graph)`. The
  graph remembers the ontology's phase order (`ActionGraph.phases`), which is
  an annotation like the labels: outside the hash, equality and the diff.
- Text, Mermaid and DOT draw it with `view="phases"`
  (`beehave graph --view phases`). The default view is unchanged.

### One JSON document, described by a published schema

- The phase view is part of the graph document, under `phase_view`, and is
  `null` when no action has a phase. A second document type was rejected: a
  UI needs the phases, the actions and the transitions to agree on ids and
  on one `graph_hash`, and two files can drift apart.
- The document is described by a JSON Schema (draft-07, the draft with the
  widest tool support), shipped in the package
  (`beehave/schemas/action-graph-1.json`), printed by `beehave schema`,
  returned by `beehave.json_schema()`, and served by the docs site at its
  `$id`.
- **Compatibility promise.** `version` in the document is the major version
  and the number in the schema's file name. Within one major version we only
  add: a new optional field, a new value where the schema says a string is
  open (diagnostic codes, source formats). Readers must ignore fields they do
  not know, and the published schema allows them, so a document written by a
  newer Beehave still validates against an older copy of the schema of the
  same major version. Removing or renaming a field, changing its type or its
  meaning, or adding a value to a closed list (`kind`, `outcome`) is a major
  change: `version` goes up, a new schema file is published next to the old
  one, and the changelog says so. Additions are listed in the changelog; a
  reader detects them by the presence of the field.
- The schema is checked in the tests only: every example and every public
  fixture is rendered and validated, against a strict copy of the schema that
  refuses unknown fields, so a field the renderer writes cannot go
  undocumented. Beehave never validates at run time and gains no dependency.

### A static, self-contained viewer

`beehave graph -f html` writes one HTML file: the document above embedded as
data, a style sheet and a script, all inline. No build step, no framework,
no network request, no font download. It draws the phase view as a vertical
list of boxes with transitions as arcs on the sides (success on the right,
failure on the left), so there is no layout engine to write or to trust. A
phase opens into its actions; labels switch between the operator's words and
the tree's names.

A full web application was rejected: it needs a build chain and a release
process of its own, and a ground station would have to adopt its framework.
One file can be opened from disk, attached to a mission report, or put in an
`<iframe>`. Every string from the tree reaches the page as text
(`textContent`, never markup), and the embedded JSON is escaped so that no
string can close the data block.

### The status-event seam

The viewer does not know where live data comes from. It accepts decoded
events only:

- `viewer.setStatus({action, status})`, where `action` is a vertex id of the
  document (`a4`) and `status` is `running`, `success`, `failure` or `idle`;
- `viewer.setTerminal("SUCCESS" | "FAILURE" | null)`;
- `viewer.reset()`.

The same events arrive as JSON lines through `viewer.receive(text)` and
through `window.postMessage` (`{"action": "a4", "status": "running"}`,
`{"terminal": "SUCCESS"}`, `{"reset": true}`), so the viewer works inside an
`<iframe>`; it posts `{"beehave": "ready", "graph_hash": ...}` to its parent
once it can take them. An event may carry `graph_hash`; when it names
another graph, the viewer says so and shows no status until the hashes agree
again. An event it does not understand is refused and changes nothing.

The page carries a content security policy that allows exactly its own style
sheet and script, by hash, and no network source.

Turning a runtime's node transitions into these events (the mapping from
runtime ids to vertex ids, the wire format, the transport) belongs to RT7 and
RT8. Both sides meet at this event and at the vertex ids of the document.

## Consequences

- A UI team gets a file to validate against, an example viewer to read, and
  a three-call API. They can also ignore the viewer and draw `phase_view`
  themselves.
- The phase view is never larger than the action graph, but it is not always
  small: a mission that alternates between two phases ten times has twenty
  visits. That is the honest picture of that mission.
- Merged edges can hide detail: `exact: false` means "open the edge". The
  text form shows it as `and ...`.
- Collapsing is still an abstraction. A path through two phase edges exists
  only if some action inside the middle box links them; the expanded box
  shows whether it does.
- The schema must be kept in step with the renderer. The strict test fails
  when a field is added without it, and a copy is served by the docs, so
  there are two files to keep identical (a test checks that too).
- The viewer's layout is deliberately plain. It reads well up to a few dozen
  boxes; beyond that a UI should draw the document its own way.
- The merge of transitions exists twice, in Python for the document and in
  the viewer's script for a half-open view. They must agree.
- No JavaScript runtime is part of the test dependencies. The unit tests
  check from Python what the page embeds and escapes; a second set of tests
  runs the script in a headless browser and is skipped where none is
  installed, as in CI today. Whoever changes the script must run them.
- `postMessage` events are accepted from any window. They can only move a
  highlight; a host that needs more control calls the API itself.
