# Operator view: concept and design

The action graph is an engineer's picture. This page describes the picture
for the person who watches the robot: what it must answer, what it shows and
hides, how live status fits in, and how a ground-control (C2) UI can adopt
it. The decisions are recorded in
[ADR 0018](adr/0018-phase-view-schema-and-viewer.md); the commands are in the
[guide](../guide/operator-view.md).

All the pictures below use the drone example
(`examples/aerial/drone_mission.xml` with `examples/beehave.yaml`).

## Who the operator is

The operator supervises one or several robots from a ground station. They
did not write the behavior tree and will not read it. They know the mission
in their own words: take off, fly out, search, come back, land. Their screen
is already full: a map, video, telemetry, alarms. They look at the mission
view for a second or two at a time, often under stress, and sometimes on a
poor display in daylight.

The safety engineer who reviews the tree and the developer who wrote it are
other readers. They are served by the action graph and by `--labels node`,
one click away.

## The three questions

The view exists to answer three questions, in this order:

1. **Where is the robot in the mission?** Which phase, and how far along.
2. **What is it doing?** The one action that is running, in the operator's
   words.
3. **What happens next if this fails?** And if it succeeds, and under which
   condition.

Before the mission the same picture answers a fourth: **what can this
mission do at all?** Which phases exist, and where each failure leads.

Anything that does not help with one of these is left out.

## The information hierarchy

```text
phase visit          Transit                       where in the mission
└── action           Flying to survey_point        what it is doing
    └── transition   on failure → Flying home      what happens next
        └── guard    if battery too low            under which condition
```

- A **phase** is a stage of the mission in the operator's vocabulary. The
  project's ontology gives each action its phase.
- A box of the view is a **phase visit**: actions of one phase that follow
  one another without leaving it. A phase the mission reaches at two
  separate places is two boxes. In the example, `Land` is reached by the
  emergency landing at the very start and by the normal landing at the end:
  `Land#1` and `Land#2`. One shared box would draw an arrow from a failed
  landing back to take-off, which the tree cannot do.
- An **action** is one box of the action graph, with its operator label.
- A **transition** says which action follows on success and on failure. The
  outcome is carried by the line (solid or dashed) and the side (right or
  left), so it needs no words.
- A **guard** is the condition on a transition. It is the only thing written
  on an arrow. It is a formula: "battery low", or "door open or (has key and
  not locked)".
- An arrow **between two phases** stands for every transition from an action
  of the first to an action of the second. Its guard says what must hold for
  the mission to go that way, and never more than each of those transitions
  requires. When the actions it leaves from require different things, it
  keeps what they all require and ends with "…": the operator is told that
  there is more, not shown a condition that may not hold. Opening the phase
  shows each transition.

## Three levels of detail

| Level | Shows | For | How |
| --- | --- | --- | --- |
| 1. Phases | One box per phase visit, the ends, the arrows between them. | The glance: where are we. | The default. |
| 2. A phase, opened | The actions of one phase, their arrows and guards; the other phases stay closed. | What is it doing, what is next. | Opens by itself on the running action; a click opens any phase. |
| 3. The action graph | Every action, with the tree's own names, ports, paths and ids. | The engineer who must match the picture to the tree. | `Node names`, the tooltip of an action, or `beehave graph` itself. |

Each level is the one above with one thing opened. Nothing moves to another
screen, and the ids are the same at every level.

The four pictures below are mockups, drawn before the graph had halted
transitions, loops and parallel regions. They still show the layout. The
viewer itself now also draws the failsafe as one thick rail that every phase
can be stopped into, a retry as a dotted arc back, and a parallel region as
a frame around its actions
([The viewer](../guide/operator-view.md#the-viewer)).

### Before the mission: the phases

![The drone mission as six phase boxes between START and the two ends](../assets/operator-view/mockup-overview.svg)

The mission reads top to bottom, in the order of the ontology's `phases`
list. Success arrows run on the right and are solid; failure arrows run on
the left and are dashed, so the two never have to be told apart by colour
alone. An arrow has words only when it has a condition.

### During the mission: the running action and what comes next

![The Transit phase opened on the running action, with two of its ways out drawn heavier](../assets/operator-view/mockup-running.svg)

The panel at the top is the answer in words: the action, its phase, and one
line per way out. The mockup shows two, success and failure. For this action
the page today lists four: on success, on failure while fewer than 3
attempts failed (again), on failure after the third, and "if interrupted
because battery critical → Emergency landing". The picture below gives the context: the phase of the
running action opens, its ways out are drawn heavier, and everything else
steps back. The path so far stays marked.

### When something fails: the fallback path

![Two failed actions marked with a cross, the dashed path that was taken, and the action now running](../assets/operator-view/mockup-failure.svg)

A failure is not an alarm by itself: the tree has a fallback, and the view
shows that it was taken. The failed actions keep a cross. The panel now
reads "on failure → FAILURE": the next failure ends the mission, and the
operator knows it before it happens.

### On a crowded screen: the strip

![A strip of phase chips with one line for the running action, a one-line status form, and the strip before the mission](../assets/operator-view/mockup-compact.svg)

A ground station rarely has room for the full picture. The strip keeps
questions 1 to 3 in 76 pixels: one chip per phase *name* (visits of the same
phase share a chip), the running action, and its ways out. The one-line
form fits a status bar. Both are drawn from the same document; neither needs
the arrows.

## What is deliberately not shown

- **Control nodes and decorators.** `Sequence`, `Fallback`, `Retry`: the
  operator does not need to know how the tree is built. They are already
  gone from the action graph.
- **Conditions as boxes.** A condition is only ever a few words on an arrow.
- **The tree's names**, by default. `FlyToWaypoint` becomes "Flying to
  survey_point". The names are one button away, because the person on the
  radio with the operator may be reading the tree.
- **Ports, blackboard keys, runtime ids, file names.** They are in the
  tooltip of an action and in the document.
- **The word "success" or "failure" on every arrow.** The line says it. A
  halted arrow does carry words, "interrupted because battery critical":
  its reason is the point.
- **History beyond the path taken.** No timeline, no durations, no tick
  counts: those belong to a log viewer.
- **Telemetry.** Battery level, position and link quality are on the
  ground station's own widgets. The view says "if battery low"; it does not
  say what the battery is.
- **Probabilities and estimates.** The view says what *can* happen next, not
  what probably will.

What the view cannot draw exactly, it says: the document's diagnostics list
every approximated node, and the viewer shows them under "places where this
picture is approximate". An operator view that looked more certain than the
analysis would be worse than none
([ADR 0004](adr/0004-approximate-and-report.md)).

## How live status fits

The view is drawn **once**, before the mission, from a document that does
not change. During the mission only two things move: which action is
running, and how the last one ended. So the live input is one small event:

```json
{"action": "a4", "status": "running"}
```

`action` is a vertex id of the document; `status` is `running`, `success`,
`failure` or `idle`. Two more events close the loop: `{"terminal": "SUCCESS"}`
(or `"FAILURE"`, or `null`) when the tree ends, and `{"reset": true}` before
a new run. An event may carry the `graph_hash` it was made for; status for
another graph is not shown.

```mermaid
flowchart LR
    robot["Robot<br/>(tree runtime)"] -- "node transitions" --> tracker["Tracker<br/>(RT7, RT8)"]
    tracker -- "{action, status}" --> view["Operator view"]
    doc[/"Graph document<br/>(once, before the mission)"/] --> view
    doc -. "runtime ids → vertex ids" .-> tracker
```

That event is the **seam**. Everything on its left is not part of this
design: reading a runtime's node transitions, mapping runtime ids to vertex
ids (the document carries `tree_node.uid` and `index` for that, see
[Node ids and paths](../guide/node-ids.md)), and the compact wire format
that sends the graph hash once and then a few bytes per change. Those are
roadmap items [RT7 and RT8](roadmap.md#runs-track). Everything on its right
is what this page describes. Either side can be replaced without the other
noticing.

From the events alone the view derives the rest: the phase of the running
action, the ways out of it, and the path taken (the transition from the
action that just ended, with that outcome, to the one that started).

## Way forward: into a ground-control UI

There are three ways in, from the least work to the most control.

1. **Embed the viewer.** `beehave graph -f html` writes one file with no
   dependency and no network access. Put it in an `<iframe>` and post the
   events to it. This is the path for a first integration and for mission
   reports.
2. **Draw the document yourself.** `beehave graph -f json` is described by a
   published [JSON Schema](../guide/operator-view.md#the-json-schema).
   `phase_view` is a small graph that is ready to draw; a strip like the one
   above needs only `phase_view.order`, the `operator` of each action, and
   the events. A UI in any language can do this, in its own style.
3. **Share only the contract.** A team that has its own mission display can
   still take the vertex ids and the event as the vocabulary between the
   robot and the display, and validate what it receives against the schema.

What an integration should settle with its robot team:

- **One document per mission version.** Generate it in CI next to the tree,
  ship both, and compare `graph_hash` on the robot and on the ground before
  take-off.
- **Who writes the ontology.** The labels are the operator's words; the
  people who train operators should review them like any other procedure.
- **Several robots.** One document per tree, one event stream per robot.
  The strip is the per-robot row; the full view opens for the selected one.
- **Lost link.** The view shows the last known state. A UI should mark it as
  stale after a timeout of its own choosing; the events carry no clock.

Later steps on the roadmap build on this page: a panel for a robotics
visualisation tool (IN18), vendor surfaces (IN20), and "why a run failed"
(RT9), which is this view replayed from a log.
