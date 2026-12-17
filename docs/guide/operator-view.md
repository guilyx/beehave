# Phase view, schema and viewer

The action graph names every action. An operator wants less: the phases of
the mission, the action that is running, and what happens next. This page
shows how to get that from Beehave: the **phase view**, the **JSON Schema**
of the document a ground-control (C2) UI can draw, and a small **viewer** it
can embed. The reasoning is in
[Operator view: concept and design](../design/operator-view.md).

You need an [ontology](configuration.md#operator-labels) that gives actions
a `phase`:

```yaml
ontology:
  phases: [Takeoff, Transit, Search, Return, Land]   # the mission order
  actions:
    TakeOff: {label: Taking off, phase: Takeoff}
    FlyToWaypoint: {label: "Flying to {waypoint}", phase: Transit}
```

The examples below use `examples/beehave.yaml`.

## The phase view

```console
$ cd examples
$ beehave graph aerial/drone_mission.xml --view phases --labels operator -q
START --[battery critical]--> Land#1
START --[battery not critical]--> Takeoff
Takeoff --[success and battery OK for the survey]--> Transit
Takeoff --[success and battery too low for the survey]--> Return
Takeoff --[failure]--> FAILURE
Takeoff, Transit, Search, Return, Land#2 --[interrupted because battery critical]--> Land#1
Transit --[success]--> Search
Transit --[failure and 3 attempts failed]--> Return
Search --[success]--> Return
Search --[failure]--> Return
Return --[success]--> Land#2
Return --[failure]--> FAILURE
Land#1 --[success]--> SUCCESS
Land#1 --[failure]--> Takeoff
Land#1 --[interrupted because battery not critical]--> Takeoff
Land#2 --[success]--> SUCCESS
Land#2 --[failure]--> FAILURE

phases:
  Takeoff: Arming the motors, Taking off
  Transit: Flying to survey_point
  Search: Taking a picture
  Return: Flying home, Looking for a landing spot, Flying to the landing spot
  Land#1: Emergency landing
  Land#2: Landing, Disarming the motors
```

Ten actions and 34 transitions became six boxes and 17 arrows. `--view phases`
works with `-f text`, `mermaid` and `dot`, and with `--labels node` or
`operator`.

### How to read it

- **A box is a phase visit**: actions of one phase that are linked by
  transitions inside that phase. A phase the mission reaches at two separate
  places gives two boxes, numbered in tree order: `Land#1` is the emergency
  landing, `Land#2` the landing at the end. One `Land` box would show a
  failed final landing leading to a new take-off.
- **Boxes are in mission order**: the order of `ontology.phases`, then the
  phases it does not list, in order of first use.
- **An arrow stands for one or more transitions** that leave the same box
  with the same outcome and reach the same box. Transitions inside a box
  are not shown.
- **A loop inside a phase is inside its box.** `Transit` retries its flight
  three times; the view shows no arrow from `Transit` to itself, only when
  the phase is left: `Transit --[failure and 3 attempts failed]--> Return`.
  A loop that goes back to an earlier phase is an arrow back to that box,
  with the loop's count in its guard:
  `Search --[success and fewer than 3 cycles done]--> Transit`.
- **A `halted` arrow leaves a phase while one of its actions runs**
  (`interrupted because …` in the operator's words). A failsafe can stop
  every phase, so all those arrows are drawn as one: the line above reads
  "any of Takeoff, Transit, Search, Return and Land#2 is interrupted when the
  battery is critical, and the emergency landing starts". Arrows are merged
  only when they are halted, reach the same box and read the same. In
  Mermaid and DOT their lines meet in a dot, and one labelled arrow goes on.
- **A halt does not join two visits.** `Land#2` can be interrupted into
  `Land#1`; they stay two boxes, because the emergency landing is not the
  landing carrying on. A halt between two actions of one visit is inside the
  box.
- **The outcome is that of the action the phase was left from**, not a
  verdict on the phase. `Takeoff --[failure]--> FAILURE` means: an action of
  Takeoff failed, and the tree ended.
- **The guard is a formula, like a transition's**:
  `Prepare --[success and (DoorOpen or HasKey)]--> Work`. It is what must
  hold for the mission to go from one box to the other, whichever action of
  the target box comes next
  ([Guards on the arrows](#guards-on-the-arrows)).
- **A label that ends with `and ...` is not the whole condition.** The
  actions the arrow leaves from require different things; the label shows
  what they all require, and nothing else. Open the phase to see each.
- **When two arrows leave one box with the same words**, each names the
  action it leaves from: `Pick --[LiftObject: success]--> Place` and
  `Pick --[SafeRelease: success]--> Abort`.
- `START`, `SUCCESS`, `FAILURE` and `SKIPPED` are kept as they are.

### Guards on the arrows

An arrow of the phase view never says more than every transition it stands
for requires. Beehave works it out per action:

1. Take one action the arrow leaves from. Its transitions into the target
   box are the ways out of one decision, so their guards are merged and
   simplified exactly like the edges between two actions
   ([Guards](guards.md)). `success and E and C` into one action of the box
   and `success and E and not C` into another give `success and E`: `C` only
   picks the action inside the box.
2. When every action the arrow leaves from gives the same formula, that is
   the guard, and it is the whole condition: the mission goes that way
   exactly when it holds.
3. When they differ, nothing is merged across them, because two actions
   never make the same check: each makes its own, at its own time. The arrow
   keeps the terms that every one of them requires and ends with `and ...`.

```text
A --[success and C and G]--> D        Prepare --[success and G and ...]--> Work
B --[success and E and G]--> D
```

Here `A` and `B` are both in `Prepare`. `G` holds whichever of them the
mission leaves from, so the arrow says `G`; it says neither `C` nor `E`,
and not `C or E` either.

Step 3 also applies when the transitions of one arrow check more than 16
different things: Beehave does not merge that many
([Large guards](guards.md#large-guards)).

With `--raw-guards` the phase view is the same picture: the same boxes, the
same arrows, and guards that say the same. Only the transitions behind each
arrow are the raw ones, one per way through the tree. (Where those ways check
more than 16 different things, the raw view shows less and ends with
`and ...`.)

### Parallel regions

A [parallel region](output-formats.md#loops-halted-actions-and-parallel-regions)
runs several actions at once.

- When all its actions have the same phase, the region is inside the visit
  of that phase, like its actions. Nothing more is drawn.
- When its branches are in different phases (or some of its actions have no
  phase), the mission is in several phases at once, and no single box can
  say so. The region then stays in the view as itself, with the two ends of
  its branches, and the boxes of its branches hang from it:

```text
Takeoff --[success]--> both
both --[branch 1]--> Search
both --[branch 2]--> Transit
both --[success]--> Land
both --[failure]--> FAILURE
Transit --[success]--> both: branch succeeded
Search --[failure]--> both: branch failed
```

Beehave says so in one info line (`phase-region-split`). A region that runs
no action at all (its branches only wait on checks) goes with the region
around it, and is a box of its own when there is none. A region has no
phase of its own in the ontology: it is always placed by its actions.

### Actions without a phase

An action the ontology gives no phase stays in the view as itself, after the
phase of the action before it, and Beehave says so once:

```text
beehave: warning: phase view: 2 of 10 actions have no phase and stay on their own: Arm, Disarm; give them a `phase` in the ontology [phase-unphased]
```

When there is nothing to show, the command fails and says what to add:

| Situation | Message |
| --- | --- |
| No config, or no `ontology:` in it | `the phase view needs an ontology, and no beehave.yaml was found. Add ...` |
| An ontology, but no action of this tree has a `phase` | `tree 'DroneMission' has no phases: no action has a phase. Give its actions a ...` |

Phases never change the graph, its hash or the default output.

## In the JSON document

`beehave graph -f json` always carries the phase view next to the action
graph, under `phase_view` (`null` when no action has a phase):

```json
{
  "schema": "beehave.action-graph",
  "version": 3,
  "guards": "simplified",
  "nodes": ["..."],
  "edges": ["..."],
  "phase_view": {
    "order": ["Takeoff", "Transit", "Search", "Return", "Land"],
    "nodes": [
      {"id": "start", "kind": "start", "label": "START"},
      {"id": "p1", "kind": "phase", "label": "Takeoff", "visit": 1, "visits": 1, "actions": ["a2", "a3"], "regions": []},
      {"id": "p5", "kind": "phase", "label": "Land", "visit": 1, "visits": 2, "actions": ["a1"], "regions": []},
      {"id": "success", "kind": "success", "label": "SUCCESS"}
    ],
    "edges": [
      {
        "from": "p1",
        "to": "p4",
        "outcome": "success",
        "branch": null,
        "guard": [
          [{"condition": "IsBatteryOK", "epoch": 0, "holds": false, "text": "not IsBatteryOK", "operator_label": "battery too low for the survey", "...": "..."}]
        ],
        "exact": true,
        "transitions": [9]
      },
      {
        "from": "p2",
        "to": "p5",
        "outcome": "halted",
        "branch": null,
        "guard": [
          [{"condition": "IsBatteryCritical", "epoch": 0, "holds": true, "text": "IsBatteryCritical", "operator_label": "battery critical", "...": "..."}]
        ],
        "exact": true,
        "transitions": [15]
      }
    ],
    "unphased": [],
    "regions": []
  }
}
```

| Field | Meaning |
| --- | --- |
| `order` | The phase names this tree uses, in mission order. Enough for a strip of chips. |
| `nodes` | The boxes in drawing order. A phase visit has `kind: "phase"`, its `visit` number out of `visits`, the ids of its `actions`, and the ids of the parallel `regions` that are inside it. Every other box is a node of the graph with the same id. |
| `nodes[].id` | `p1`, `p2`… in mission order. Display ids, like `a1`: they change when the tree or the phase list does. |
| `edges[].guard` | What holds whenever the mission goes this way, in the same form as the graph's guards: a list of alternatives, each a list of terms. `[]` is no guard. Every transition the arrow stands for requires at least this ([Guards on the arrows](#guards-on-the-arrows)). |
| `edges[].exact` | `true` when `guard` is the whole condition: each action the arrow leaves from goes on to the box `to` exactly when it holds. `false` when those actions require different things; `guard` then has only the terms they all require. Show it as "and more". |
| `edges[].transitions` | The transitions the arrow stands for, as indexes into the document's `edges`: merged transitions with `"guards": "simplified"`, ways through the tree with `"guards": "raw"`. |
| `edges[].outcome` | `success`, `failure` or `halted`; `null` out of `start` and for the start of a branch. There is one `halted` edge per box that can be stopped: the document does not merge them, a drawing may. |
| `edges[].branch` | For an edge that starts a branch of a region that is a box of its own: the branch, from 0. Otherwise `null`. |
| `unphased` | The ids of the actions without a phase. |
| `regions` | The ids of the parallel regions that are boxes of their own, because their actions are not all in one phase. |

It is hierarchical: a phase lists its actions, an action is a node of the
graph, and an arrow lists its transitions. A UI can open any of them without
asking Beehave again.

## The JSON Schema

The document is described by a JSON Schema (draft-07):

```console
$ beehave schema                      # print it
$ beehave schema -o action-graph.json # or write it to a file
```

```python
import beehave

schema = beehave.json_schema()  # a dict
```

It ships in the package (`beehave/schemas/action-graph-3.json`) and is
published at
<https://guilyx.github.io/beehave/schema/action-graph-3.json>, which is its
`$id`. It describes the source format, the provenance of every vertex and
guard term (`tree_node`, `location`), the guard language (alternatives of
terms, each with its `key` and `epoch`), whether the guards are simplified
or raw (`guards`), the approximation flags (`diagnostics`) and the phase
view.

Beehave writes version 3. The schema of version 2, which Beehave 0.5 to 0.10
wrote, is still shipped and published next to it
([action-graph-2.json](https://guilyx.github.io/beehave/schema/action-graph-2.json),
`beehave schema --document-version 2`, `beehave.json_schema(version=2)`): a
document one of those releases wrote validates against it. Version 2 gained
fields without a new version: `operator` on nodes and `operator_label` on
guard terms in 0.7, `phase_view` and `text` on guard terms in 0.8. The
schema has those four as optional, so a reader of version 2 documents must
not rely on them; everything else is required. Version 1
documents (a guard as one flat list of terms) were written before any schema
was published, so there is no `action-graph-1.json`.

Version 3 is the version with loops, halted transitions and parallel regions
([ADR 0021](../design/adr/0021-loops-halted-edges-and-parallel-regions.md)).
Against version 2 it has:

| Where | Version 3 |
| --- | --- |
| `edges[].outcome`, `phase_view.edges[].outcome` | Can be `halted`. It is now an **open list**: a later outcome will not be a new version, and a reader must not take a transition whose outcome it does not know. |
| `nodes[].kind`, `phase_view.nodes[].kind` | Can be `parallel`, `branch_success` or `branch_failure`. Still a closed list. |
| `nodes[].region`, `edges[].branch`, `regions` | New and required: the parallel regions. |
| `phase_view.edges[].branch`, `phase_view.nodes[].regions`, `phase_view.regions` | New and required: where the regions are in the phase view. |
| `edges` | Can form cycles. A reader that walked the graph as a DAG must stop doing so. |

A version 2 reader refuses a version 3 document by its `version`, as it
should: a `halted` transition read as "the action ended" would be a wrong
arrow.

Beehave does not validate at run time and does not depend on a JSON Schema
library. To check a document yourself, use any validator:

```python
import json, jsonschema  # pip install jsonschema

document = json.load(open("mission.json"))
jsonschema.validate(document, beehave.json_schema())
```

### What a version means

`version` in the document is the **major** version, and the number in the
schema's file name.

| Change | Example | Effect |
| --- | --- | --- |
| Minor: something is added | A new optional field; a new diagnostic code or source format. | `version` stays. The changelog lists it. |
| Major: something a reader relies on changes | A field is removed or renamed; its type or meaning changes (version 2: a guard became a list of alternatives); a closed list (`kind`, `severity`, `guards`, and in version 2 `outcome`) gains a value (version 3: `halted`, parallel regions). | `version` goes up, and a new schema file is published next to the old one. |

So a reader should:

- check `schema` and `version`, and refuse a `version` it does not know;
- **ignore fields it does not know**. The published schema allows them, so a
  document from a newer Beehave still validates against an older copy of the
  schema of the same version;
- treat a field that was added later as optional, and detect it by its
  presence.

## The viewer

```console
$ beehave graph aerial/drone_mission.xml -f html -o mission.html
```

`mission.html` is one self-contained page: the document above, a style sheet
and a script, all inline. No build step, no framework, no font or script
from the network; it opens from disk. In Python: `beehave.to_html(graph)`.

- It draws the phase view top to bottom, success arrows on the right,
  failure arrows (dashed) on the left.
- Click a phase to open it into its actions, with the guards on the arrows.
  `Open all` shows every action.
- `Operator labels` / `Node names` switches the words. The tooltip of an
  action always has its node name, id, path and ports.
- Click an action to read what follows it: "on failure, if battery low →
  Flying home · Return". A guard with alternatives is written in full:
  "on success, if door open or (has key and not locked) → …".
- **A halted transition is a thick arrow** on the right, with its reason:
  "interrupted because battery critical" ("halted because
  IsBatteryCritical" with node names). When several boxes are halted into
  the same box for the same reason, they share one rail and one label: the
  failsafe of the drone is one rail with five stubs, not five arrows.
- **A loop is a dotted arrow marked ↻.** An action that is tried again has a
  small arrow from itself to itself, shown when its phase is open; inside a
  closed phase a retry is not drawn. What follows reads "on failure, while
  fewer than 3 attempts failed → again", and for a loop over several actions
  "on success, while fewer than 3 cycles done → back to Flying".
- **A parallel region is a dashed frame** inside its open phase, around the
  region (`∥ Searching`), its actions and the two ends of its branches.
  Click the region to read what makes it end and how its branches start
  ("starts branch 2, if door open → Tracking"). A region that runs several
  phases at once is a box of its own in the column
  ([Parallel regions](#parallel-regions)).
- The guard on an arrow between two closed phases is the one of the
  document's phase view. With one of them open, the page shows the
  transitions as they are and simplifies nothing: where an arrow stands for
  several transitions with different guards, it shows the terms they all
  have, then "…".
- It follows the system's light or dark theme; set `data-theme="light"` or
  `"dark"` on `<html>` to pin one.

`--labels node` makes the page start with the tree's names. A tree without
phases has no page; the command says what to add, as above.

### Driving it live

A host page drives the viewer through `window.beehaveViewer`:

```js
const viewer = window.beehaveViewer;

viewer.setStatus({action: "a4", status: "running"});
viewer.setStatus({action: "a4", status: "failure"});
viewer.setStatus({action: "a6", status: "running"});
viewer.setTerminal("SUCCESS");   // or "FAILURE", or null to clear
viewer.reset();                  // before a new run
```

| Call | Meaning |
| --- | --- |
| `setStatus({action, status})` | `action` is the id of an action of the document (`a4`); a region is not an action and has no status. `status` is `running`, `success`, `failure` or `idle`. `idle` for an action that was running means it was halted; otherwise it forgets the action. |
| `setTerminal(name)` | The tree ended: `"SUCCESS"`, `"FAILURE"` (or `"SKIPPED"`); `null` clears it. |
| `reset()` | Clear every status and the path taken. |
| `receive(events)` | The same, as data: one event object, or text with one JSON event per line. |
| `setLabels("operator" \| "node")`, `expandAll(true \| false)` | What the buttons do. |
| `graphHash`, `version` | The `graph_hash` of the embedded document; the API version (1). |

Each call returns `true` when the event was applied and `false` when it was
refused (an unknown id, an unknown status, another graph). A refused event
changes nothing.

When an action is running, the viewer highlights it, opens and marks its
phase, draws its ways out heavier and writes them in the panel at the top.
When the next action starts, the transition from the action that just ended
is marked as taken, so a failure shows the fallback path that followed it.
An action that goes from `running` to `idle` was halted: the next action
that starts marks its halted transition. A retry marks the arrow back.
Several actions may run at once: a step into a parallel region marks the
transition into the region and the start of the branch, and a step out of it
marks the end of the branch and, when the region has only one transition to
what runs next, that one. The API, its version (1) and the events are the
ones of the first viewer; only the reading of `idle` after `running` is new.

The events as JSON, one per line:

```json
{"action": "a4", "status": "running"}
{"terminal": "SUCCESS"}
{"reset": true}
```

An event may carry `"graph_hash": "sha256:…"`. If it is not the hash of the
embedded document, the viewer says that the status is for another version of
the tree and shows none until an event with the right hash arrives, or
`reset()` is called. Send the hash with the first event of a run.

### In an iframe

The same JSON lines arrive through `window.postMessage`:

```html
<iframe id="mission" src="mission.html"></iframe>
<script>
  const frame = document.getElementById("mission");
  window.addEventListener("message", (message) => {
    if (message.data && message.data.beehave === "ready") {
      // The viewer is loaded; message.data.graph_hash is the graph it shows.
      frame.contentWindow.postMessage('{"action": "a2", "status": "running"}', "*");
    }
  });
</script>
```

The message is either one event object or text with one JSON event per line.
The viewer posts `{"beehave": "ready", "graph_hash": …}` to its parent when
it can take events. Read [Who can send events](#who-can-send-events) before
you put this on a page that others can frame.

!!! note "Where the events come from"

    The viewer does not connect to a robot. Something else turns the node
    transitions of a running tree into these events; that is roadmap items
    RT7 and RT8. The event above is the agreed boundary between the two. See
    [How live status fits](../design/operator-view.md#how-live-status-fits).

### Security

A tree file may come from anywhere, so its strings are treated as untrusted:
node names, port values and labels enter the page only inside the embedded
JSON, escaped so that none can close the data block, and the script writes
them as text, never as markup. The page carries a content security policy
that allows its own style sheet and script (by hash) and nothing else, so it
cannot load or send anything.

#### Who can send events

By default the viewer takes `postMessage` events from any window: any page
that holds a reference to the viewer's window can send them. That is the
page that embeds it, every other frame on that page, a page that opened it,
and any site that puts your published `mission.html` in a frame of its own.
Such a window cannot read or change the page, but it can do everything the
events can do:

- show an action as running or finished, and show the mission as ended
  (`{"terminal": "SUCCESS"}`), whatever the robot is doing;
- hide the real status, by sending an event with another `graph_hash`: the
  viewer then shows nothing until a matching event or a reset, and prints
  the first 22 characters of the hash it was sent in its warning banner;
- learn the `graph_hash` of the page, from the `ready` message, if it is the
  viewer's parent.

On an operator's screen the highlight is the picture of what the robot is
doing, so treat it as you treat the link to the robot. If the page can be
framed or opened by anything you do not control, name the page that embeds
it: `beehave graph -f html --allowed-origin https://gcs.example` (in Python,
`to_html(graph, allowed_origin="https://gcs.example")`) writes the origin on
the page's root element (`data-allowed-origin`). The viewer then takes a
message only when `event.origin` is that origin *and* `event.source` is its
parent window, and it posts `ready` to that origin only.

The origin is a scheme, a host and a port if it is not the default one,
written as the browser reports it; `*` and `null` are refused. A page opened
from disk (`file://`) has no origin to name, so this needs the host page to
be served. Calling `window.beehaveViewer` from your own code, in a
same-origin iframe, does not close the `postMessage` channel: name your
origin as well.

On your side, post to the viewer's origin rather than to `"*"` when the page
is served (`frame.contentWindow.postMessage(event, "https://viewer.example")`),
and check `message.origin` and `message.source === frame.contentWindow`
before you trust a `ready` message.

A text with many events is drawn once, and everything that arrives by
`postMessage` is drawn at most once per frame, so a window that sends
events faster than the screen refreshes does not keep the page busy.

### Limits

The layout is deliberately simple: one column, arcs on the sides. It reads
well up to a few dozen boxes. For a larger mission, or for a look that
matches your UI, draw the JSON document yourself: the strip in the
[design page](../design/operator-view.md#on-a-crowded-screen-the-strip)
needs only `phase_view.order`, each action's `operator` and the events.

## In Python

```python
import beehave

config = beehave.load_config("examples/beehave.yaml")
result = beehave.analyze("examples/aerial/drone_mission.xml", config=config)

view = result.phase_view  # or beehave.phase_view(result.graph)
[phase.label for phase in view.phases]
# ['Takeoff', 'Transit', 'Search', 'Return', 'Land#1', 'Land#2']

for edge in view.outgoing("p1"):
    edge.target, edge.outcome, str(edge.guard), edge.exact  # the guard is a beehave.Guard
    view.sources(edge, result.graph)  # the actions it leaves from: ('a3',)

view.box_of("a4")  # 'p2': the box that holds an action
view.unphased  # ids of the actions without a phase
bool(view)  # False when no action has a phase

print(beehave.to_text(result.graph, view="phases", labels="operator"))
html = beehave.to_html(result.graph)
```

`beehave.require_phase_view(graph)` returns the view or raises a
`BeehaveError` that says what is missing.
