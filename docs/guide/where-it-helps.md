# Where it helps

## Why another tool

A behavior tree decides what a robot does next, and the file that holds it is
written for the executor, not for people. What happens when a step fails is
spread over fallbacks, decorators, reactive nodes, subtrees in other files or
ROS packages, and blackboard remapping. To answer *"what does the robot do if
this step fails halfway through the task?"*, whether it flies, drives or
grasps, you tick the tree in your head. So does every reviewer, every time.

The tools around behavior trees answer other questions:

- editors and monitors (Groot, Groot2) show the tree as written, or as it runs
  on a robot;
- renderers (`py-trees-render`, Nav2's `bt2img.py`) draw the parent/child
  structure;
- model checkers (BehaVerify and others) need the tree rewritten in their own
  language first.

Beehave reads the file you ship, with nothing built and no robot running, and
answers three questions:

- **Which actions exist** in this tree?
- **What has to be true** for each one to run?
- **What runs next** on success, on failure, and when the action is halted?

The [prior art survey](../research/prior-art.md) compares the existing tools
in detail.

## Reviewing a change

An XML diff shows which tags moved, not what the robot now does. Removing the
`ForceSuccess` around the survey of the
[drone example](examples.md#aerial-a-drone-survey-mission) is a two-line
change that looks like a clean-up:

```diff
         <TakeOff altitude="{cruise_altitude}"/>
-        <ForceSuccess>
           <Sequence name="survey">
             ...
           </Sequence>
-        </ForceSuccess>
         <SubTreePlus ID="ReturnToLaunch" __autoremap="true"/>
```

The diff of the two text graphs shows what it changes:

```diff
-TakeOff --[success and not IsBatteryOK]--> FlyHome
+TakeOff --[success and not IsBatteryOK]--> FAILURE
-FlyToWaypoint --[failure and 3 attempts failed]--> FlyHome
+FlyToWaypoint --[failure and 3 attempts failed]--> FAILURE
-CaptureImage --[failure]--> FlyHome
+CaptureImage --[failure]--> FAILURE
```

When the battery is low after take-off, or the survey fails, the drone no
longer flies home: the tree ends in `FAILURE` with the drone in the air.
Commit the text graph next to the tree and this diff shows up in the pull
request, where reviewers already look. [`beehave diff`](diff.md) compares two
versions of a tree directly, and can fail a CI job when the behaviour changed.

## Safety and failure reviews

Every failure transition is listed, with the conditions that lead to it. A
hazard review (an FMEA, a test-flight briefing) can walk them one by one
instead of rebuilding them from the XML. Safety engineers, test pilots and
operators can read the graph without reading the XML.

In the drone example, "what if the emergency landing fails?" takes one arrow
to answer, and the answer is a gap: `LandNow` fails over to `Arm`, so the
drone would start the mission again. [`beehave lint`](lint.md) reports such
gaps for you: failures nothing handles, branches that never run, and, for the
actions you tag as safety actions, a failure the tree carries on from.

```console
$ beehave lint examples/aerial/drone_mission.xml -q
examples/aerial/drone_mission.xml:14: warning: when LandNow fails, Arm runs next, although it otherwise starts only when not IsBatteryCritical [fall-through BH204]
    node: mission_with_failsafe/failsafe/LandNow
    edge: LandNow --[failure]--> Arm
    edge: START --[not IsBatteryCritical]--> Arm
...
```

With `-c examples/beehave.yaml`, where `LandNow` is tagged as a safety action,
the same gap is an error, `safety-fall-through` (`BH205`).

## A CI check that needs no robot

No ROS install, no C++ build, no plugins. Beehave exits with an error when the
XML is malformed or a subtree cannot be found, across files, `<include>`s and
ROS packages. Committed graphs fail CI when the tree changes and the graph was
not updated ([Use in CI](cli.md#use-in-ci)).

## Migrations

Moving from BT.CPP v3 to v4 (as Nav2 did between Humble and Jazzy), or porting
a tree between BT.CPP and py_trees: the same tree must give the same graph, so
comparing the two graphs checks the port. Beehave's own tests hold its
[examples](examples.md#every-example-in-three-formats) and public BT.CPP v3/v4
pairs to that rule.

## Diagrams that stay true

Mermaid output renders on GitHub, GitLab and most docs sites. Generate the
diagram from the tree and it cannot drift from what the robot runs
([Output formats](output-formats.md#mermaid)).

## Input for other tools

`-f json` gives every action with its ports and source line, every transition
with a structured guard, and every warning. Build a test plan from it (one
simulation scenario per failure transition), check a naming rule, or feed an
operator UI. The document has a published JSON Schema
([The JSON Schema](operator-view.md#the-json-schema)).

## A view for the operator

Give each action a mission phase in `beehave.yaml`, and `--view phases`
collapses the graph into them: `Transit --[failure and 3 attempts failed]-->
Return`. `-f html` writes one self-contained page that draws that view and
takes live status events from a ground-control UI
([Phase view, schema and viewer](operator-view.md)).

## What Beehave is not

- **Not an editor or a runtime monitor.** Groot2 does that.
- **Not a proof.** The graph shows what the tree can do; temporal-logic checks
  are an optional later phase of the [roadmap](../design/roadmap.md).
- **Not exact everywhere.** Loops, reactive nodes and `Parallel` are drawn
  exactly where a static graph can; custom nodes and the cases it cannot draw
  are approximated, and every approximation is printed as a warning
  ([node support](../design/walk.md#node-support)).
