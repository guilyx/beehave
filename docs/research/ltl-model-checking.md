# Spike: temporal safety rules and model checkers

A time-boxed feasibility study for the roadmap's Phase 4a and 4b, the Safety
track items SV2, SV9 and SV13 to SV15, and the open decision D5. It comes with
a prototype in [`experiments/ltl`](https://github.com/guilyx/beehave/tree/main/experiments/ltl),
which is not part of the `beehave` package.

!!! note "How to read this page"
    Everything under [Results](#results) was run for this spike, on Linux
    x86-64 with Python 3.10, and can be run again with the commands shown.
    Claims that were **not** checked are listed under
    [Not verified](#not-verified). The prototype is throwaway code with tests,
    not a feature.

## Summary

- **Go for a subset.** The three rule patterns of Phase 4a (precedence,
  absence after, response) are graph searches. A 200-line check in plain
  Python gives the same verdicts as NuSMV on every case tried, with shorter
  witness paths, in a fraction of a millisecond, and with no dependency. Build
  that as SV2. No model checker is needed for it, as the roadmap assumed.
- **Exporting the action graph to SMV works and is cheap**, under 200 lines.
  NuSMV 2.6.0 (LGPL) checked all the rules and its counterexamples map back
  to actions, stable paths and file:line. It is worth keeping in two roles: as
  a test oracle for the Python check, and as a way to check free-form LTL
  (for example a rule about a guard). It is **not** a way to get stronger
  guarantees: it checks the same graph, so it is wrong in the same places.
- **A verdict is only as good as the graph.** On the drone example, the rule
  "after `Arm`, never `LandNow`" *holds* on the graph and is *false* on the
  tree, because the reactive failsafe can interrupt the mission and those
  edges are not drawn yet. Until Phase 2 removes the approximations, "holds"
  means "holds on the graph as drawn", and the tool must say so. Violations
  are useful today: the prototype finds the two gaps the examples describe and
  two more.
- **Rules about data and timing need a model of the tree, not of the graph.**
  That is BehaVerify's ground (SV9). A hand-written BehaVerify model of the
  drone example ran under NuSMV here and found the preemption the graph
  misses. Generating such models is a medium-to-large item of its own. Keep
  it optional, and do not start it before Phase 2.
- **D5.** "Write a text model, call the verifier as an optional subprocess"
  works as proposed. NuSMV was enough for everything in this spike, so
  nothing here depends on a tool with a non-commercial licence.

## Question

Can Beehave check safety rules written in linear temporal logic on a tree,
such as

- "never `TakeOff` before `Arm` succeeded",
- "every failure in flight eventually reaches `Land`",
- "after an emergency stop, no motion action",

by exporting a model to an existing model checker? Is it worth building, and
how does the work split between Phase 4a (graph rules, no model checker) and
Phase 4b (model checking, optional)?

## Method

1. Read the roadmap, the [literature](literature.md) and
   [prior art](prior-art.md) notes, [ADR 0004](../design/adr/0004-approximate-and-report.md)
   and [ADR 0005](../design/adr/0005-python-minimal-dependencies.md).
2. Write a prototype with two back ends that answer the same rule file:
   an SMV export checked by NuSMV, and a check in plain Python.
3. Run both on the three trees in `examples/`, in BT.CPP v3 and v4, with three
   to six rules each, including rules that must fail.
4. Compare the two back ends on 1,500 random graphs with cycles, guards with
   alternatives, conditions read again after a write, and gaps in the guards.
5. Measure state counts and run time, on the examples, on the largest trees of
   the test corpus and on synthetic graphs up to 2,000 actions.
6. Write the drone example by hand in BehaVerify's input language and check
   it, to see what a tree-level model adds and costs.

Tools used, all without root and outside the repository:

| Tool | Version | Where it came from | Licence, as found |
| --- | --- | --- | --- |
| NuSMV | 2.6.0, the Linux 64-bit binary (compiled in October 2015) | `nusmv.fbk.eu/distrib/NuSMV-2.6.0-linux64.tar.gz`, 7.5 MB | LGPL 2.1: the `README.txt` and `LGPL-2.1` file in the archive |
| BehaVerify | commit `a9b768d` (2026-08-26) | [verivital/behaverify](https://github.com/verivital/behaverify) | MIT: the `LICENSE` file |

nuXmv was not downloaded or run: its [licence page](https://nuxmv.fbk.eu/license.html)
says it "can be used only for non-commercial or academic purposes".

## The model

The action graph is already a small state machine, so the model is direct.
Both back ends use the same one.

| Part of the model | What it is | What it abstracts away |
| --- | --- | --- |
| `state` | The vertex the tree is in: `start`, an action, `success`, `failure` (and `skipped` in v4). | Which control nodes are active. The walk already removed them. |
| `outcome` | How the current action ends. Free: the checker tries success and failure. | Why an action fails. `RUNNING` is not modelled: one step is "an action ends and the next one starts". |
| One boolean per check a guard makes | The value of that check when the action ends. Free at every step. A check is a condition key at an epoch ([Guards](../guide/guards.md#what-counts-as-one-check)): a condition read again after a blackboard write is a second boolean. | All data. The checker knows nothing about batteries or blackboards, so `IsBatteryCritical` and `IsBatteryOK` can both be true, and two script checks such as `mode == 1` and `mode == 2` are unrelated booleans. |
| Transitions | One per edge: source, outcome, guard, target. A guard is a disjunction of conjunctions and is written as one. The ends of the tree repeat forever. | Time. There are no ticks, delays or timeouts. |
| `no_edge` | A sink entered when no edge can be taken. | Nothing: it turns a gap in the guards into something the checker reports. |

### Guards, and which graph is checked

Since [ADR 0016](../design/adr/0016-simplified-guards.md) a guard is a
formula: a list of alternatives, each a list of checks that must all hold.
`beehave.analyze()` merges the edges between two vertices and simplifies
their guards by default; `simplify=False` gives the raw graph, one edge per
way through the tree. The prototype reads both, and encodes a guard the same
way in both back ends:

- **A guard holds when one alternative holds.** In SMV an edge is
  `state = a1 & outcome = succeeded & ((c6 & c7) | (!c6 & !c8 & c2))`. In
  Python an edge can be taken when one of its alternatives does not ask for a
  check and its opposite.
- **An atom is a condition key at an epoch**, never a key alone. The same
  condition read before and after a blackboard write is two booleans, so
  `C and not C` across a write can be taken, and `C and not C` with no write
  in between cannot. A free-form rule names the read it means:
  `cond(IsDoorOpen@0)` before the write, `cond(IsDoorOpen@1)` after it;
  `cond(IsDoorOpen)` is refused when there are two.

**The prototype checks the simplified graph**, the default, for three
reasons:

1. It is the graph Beehave prints. A witness that says
   `--[failure and (A or B)]-->` uses the same edge and the same label as
   `beehave graph`.
2. It gives the same answers. Merging keeps, for each target, exactly the
   values of the checks under which it is reached, so the reachable states,
   the gaps and every verdict are the same on both graphs. This was checked,
   not assumed: see [Results](#simplified-and-raw-graphs).
3. The SMV model is smaller, because checks that decide nothing are gone.

What is lost is which way through the tree an edge stands for: a witness on
the simplified graph shows the merged guard. `--raw-guards` on the
prototype's command line checks the raw graph instead, as it does for
`beehave graph`.

### Rules

A rule file is YAML. The pattern names are Dwyer's
[specification patterns](https://people.cs.ksu.edu/~dwyer/SPAT/absence.html),
with the global scope:

```yaml
rules:
  - id: arm-before-takeoff
    pattern: precedence # "before" never happens unless "require" happened
    require: { action: Arm, outcome: success }
    before: TakeOff
  - id: no-rearm-after-emergency-landing
    pattern: absence_after # once "after" happened, "never" does not happen
    after: LandNow
    never: Arm
  - id: flight-failure-lands
    pattern: response # every "trigger" is followed by "response"
    trigger: { action: [FlyToWaypoint, CaptureImage, FlyHome], outcome: failure }
    response: Land
  - id: survey-needs-battery
    pattern: ltl # free-form, model checker only
    formula: G ((at(TakeOff) & X at(FlyToWaypoint)) -> cond(IsBatteryOK))
```

| Pattern | LTL written to the model | The same thing as a graph search |
| --- | --- | --- |
| `precedence` | `(G !before) \| (!before U require)` | No path reaches `before` through states where `require` has not happened. |
| `absence_after` | `G (after -> G !never)` | No path reaches `after` and then `never`. |
| `response` | `G (trigger -> F response)` | No path reaches `trigger` and then avoids `response` forever: by ending, or by looping. |

A name is an action's label, its stable path or its vertex id.
`type:FollowPath` names every action of that node type. This distinction
mattered: in the mobile example `FollowPath`, `FollowNewPath` and
`FollowDockPath` are three instances of one node type, and a first version
that matched by type gave a witness through the wrong action.

## Routes compared

| | (a) Action graph to SMV, NuSMV | (b) Tree to BehaVerify, then SMV | (c) Plain Python on the action graph |
| --- | --- | --- | --- |
| **What is modelled** | The action graph. | The tree, tick by tick: every node's status, `RUNNING`, memory, and variables you declare. | The action graph. |
| **What must be abstracted** | Checks become free booleans. No data, no ticks, no timing. Approximated nodes stay approximated. | Each action and condition needs a hand-made model: which values it returns and which variables it reads and writes. Variables must be finite to use NuSMV. | Same as (a). |
| **Rules** | Any LTL (and CTL, invariants) over actions, outcomes and conditions. | LTL, CTL and invariants over node status and variables. | The three patterns. More patterns are more code. |
| **Counterexample** | A list of states: action, outcome, condition values. Maps to action, stable path and file:line through the vertex id. Not always the shortest. | A list of ticks with every variable of every node, about 170 lines for a four-state trace of the drone. Nodes appear by name, so mapping back needs unique generated names. | The shortest path, as actions with the edge taken. |
| **Sees preemption, loops, timing** | Only what the graph draws. | Preemption and memory: yes (shown below). Loop counts and timing: only if modelled as variables. | Only what the graph draws. |
| **Licence** | NuSMV: LGPL 2.1 (checked). nuXmv: non-commercial or academic only (checked on its site, not run). | BehaVerify: MIT (checked). It targets nuXmv, but the two models it generated here ran under NuSMV. | None. |
| **Install burden** | One 7.5 MB binary on `PATH`. We found no PyPI package that installs it: `pynusmv` offers a source archive only. | BehaVerify plus textX, Jinja2, py_trees, graphviz, and for a full install onnx, onnxruntime, pandas, matplotlib and pillow, plus a model checker. | None. |
| **Run time, examples** | 7 to 10 ms per rule, mostly process start. | 0.2 s to generate, 41 ms to check three rules. | 0.2 to 0.4 ms per rule. |
| **States, drone example** | 104 | about 10 million (2^23.3) | 26 |
| **Effort to productise** | S | M to L | S to M, as SV2 |
| **Verdict of this spike** | Keep, as an oracle and for free-form LTL. | Optional, on demand, after Phase 2. | Build it: this is Phase 4a. |

### (d) Other back ends, briefly

None of these was run.

| Tool | What it would add | What stands in the way |
| --- | --- | --- |
| [Spot](https://spot.lre.epita.fr/) | Turning any LTL formula into an automaton, to check free-form LTL inside Python without NuSMV. | No package named `spot` on PyPI (checked). GPL-3.0 as far as we know (not checked), so it could only be an optional external tool, like the others (D5). |
| [Storm](https://www.stormchecker.org/) | Probabilities: "the chance of reaching `FAILURE`" (SV8). | Its Python bindings are GPL-3.0 (roadmap, D5). A different question from this spike: it needs a probability per action. |
| [UPPAAL](https://uppaal.org/) | Time: `Timeout`, `Delay`, deadlines. | Free for academia only (roadmap, D5). The action graph has no clocks to export. |
| Fiacre and Tina (SV15) | Time, with a published BT encoding ([literature](literature.md)). | Needs a tree-level export, like route (b). |
| AS2FM (SV14) | Statistical checking of BT.CPP trees with ROS models. | Needs leaf models, like route (b). |

## Prototype

In [`experiments/ltl`](https://github.com/guilyx/beehave/tree/main/experiments/ltl),
about 1,050 lines with a 750-line test file:

| File | What it does |
| --- | --- |
| `rules.py` | The YAML rule format. |
| `explicit.py` | Route (c): the three patterns as graph searches, with a shortest witness. |
| `smv.py` | Route (a): the graph and the rules as SMV text. |
| `nusmv.py` | Finds NuSMV (`PATH` or `BEEHAVE_NUSMV`), calls it as a subprocess, reads the trace back. |
| `model.py` | Verdicts, witnesses and how they are printed. |
| `rules/*.yaml` | Rules for the three examples. |
| `behaverify/drone_mission.tree` | Route (b): the drone example written by hand in BehaVerify's language. |

```console
$ python -m experiments.ltl examples/aerial/drone_mission.xml \
    --rules experiments/ltl/rules/aerial.yaml --backend both --smv drone.smv
```

`--backend explicit` needs nothing installed. The default runs NuSMV too when
it is found. The tests that need NuSMV are skipped without it. `--raw-guards`
checks the graph before guards are simplified.

It lives outside `src/`, so it is not in the wheel, not exported from
`beehave` and not in the CLI. The coverage floor measures `beehave` only and
is not affected; ruff checks the folder like any other, and mypy was told to.
It adds no dependency: the rule files are read with PyYAML, which the core
already uses.

The SMV text for the drone example, shortened:

```text
--   a1 = LandNow  examples/aerial/drone_mission.xml:14  path mission_with_failsafe/failsafe/LandNow
--   a2 = Arm  examples/aerial/drone_mission.xml:17  path mission_with_failsafe/mission/Arm
--   c1 = IsBatteryCritical
-- NOT EXACT: examples/aerial/drone_mission.xml:11: warning: ReactiveFallback "mission_with_failsafe": walked like a Fallback; ...
MODULE main
VAR
  state : {start, a1, a2, a3, a4, a5, a6, a7, a8, a9, a10, success, failure, no_edge};
  outcome : {succeeded, failed};
  c1 : boolean;
  c2 : boolean;
DEFINE
  resting := (state = success | state = failure | state = no_edge);
  can_move :=
      (state = start & c1)
    | (state = start & !c1)
    | ...
INIT
  state = start
TRANS
      (state = start & c1 & next(state) = a1)
    | (state = start & !c1 & next(state) = a2)
    | (state = a1 & outcome = succeeded & next(state) = success)
    | (state = a1 & outcome = failed & next(state) = a2)
    | ...
    | (resting & next(state) = state)
    | (!resting & !can_move & next(state) = no_edge)
INVARSPEC NAME guards_total := state != no_edge;
-- no-rearm-after-emergency-landing: after LandNow, never Arm
LTLSPEC NAME r2_no_rearm_after_emergency_landing := G ((state = a1) -> G !(state = a2));
```

No guard of the three examples needs an alternative. A public tree of the
test corpus, a mission orchestrator with 9 actions, has some, and reads the
same script conditions again after blackboard writes:

```text
--   c2 = contingency_inactive == true  (after 1 blackboard write(s))
--   c4 = contingency_inactive == true  (after 2 blackboard write(s))
--   c7 = contingency_inactive == true
...
      (state = start & ((c1 & c2) | (!c1 & !c3 & c4)) & next(state) = success)
    | (state = start & ((c1 & !c2) | (!c1 & !c3 & !c4)) & next(state) = failure)
    | (state = start & !c1 & c3 & c5 & next(state) = a2)
    | ...
    | (state = a6 & outcome = failed & (c10 | !c7) & next(state) = failure)
```

## Results

### Verdicts on the examples

A real model checker was run: NuSMV 2.6.0. Both back ends gave the same
verdict for every rule, on the BT.CPP v3 and v4 versions of each example.

| Example | Rule | Pattern | Verdict | Note |
| --- | --- | --- | --- | --- |
| Aerial | `arm-before-takeoff` | precedence | holds | |
| | `no-rearm-after-emergency-landing` | absence after | **violated** | The gap in the examples README: a failed `LandNow` leads to `Arm`. |
| | `no-emergency-landing-once-armed` | absence after | holds | **Wrong on the real tree**, see [Soundness](#soundness). |
| | `waypoint-failure-flies-home` | response | holds | |
| | `flight-failure-lands` | response | **violated** | `FlyHome` fails, then `FindLandingSpot` or `FlyToLandingSpot` fails: the tree ends in the air. |
| | `survey-needs-battery` | free-form LTL | holds | NuSMV only. |
| Mobile | `plan-before-follow` | precedence | holds | |
| | `no-driving-after-docking` | absence after | holds | |
| | `path-failure-replans` | response | **violated** | Every recovery fails and the tree gives up. |
| Manipulation | `grasp-before-lift` | precedence | holds | |
| | `no-grasp-after-safe-release` | absence after | holds | |
| | `carry-failure-releases-safely` | response | **violated** | The missing failure path in the examples README: a failed `MoveToPlace` ends with the object in the gripper. |
| | `lift-needs-grasp-check` | free-form LTL | holds | NuSMV only. |

The start of the output for the drone example:

```console
$ python -m experiments.ltl examples/aerial/drone_mission.xml --rules experiments/ltl/rules/aerial.yaml --backend both
DroneMission (btcpp-v3): 10 actions, 23 edges, 2 conditions (simplified guards)
explicit model: 26 reachable states
guards: an edge can always be taken
NuSMV model: 104 reachable states out of 112; guards_total is true
approximations: 3; each verdict is about the graph as drawn, not the tree
  - examples/aerial/drone_mission.xml:11: warning: ReactiveFallback "mission_with_failsafe": walked like a Fallback; its conditions are re-checked every tick, but preemption edges are not shown yet [approximated]
  - examples/aerial/drone_mission.xml:12: warning: ReactiveSequence "failsafe": walked like a Sequence; its conditions are re-checked every tick, but preemption edges are not shown yet [approximated]
  - examples/aerial/drone_mission.xml:22: warning: RetryUntilSuccessful: the retry loop is folded into a note; the loop edge is not shown yet [approximated]
HOLDS          arm-before-takeoff: TakeOff never happens before Arm ends in success
  [explicit] holds (0.2 ms)
  [nusmv] holds (8.1 ms)
VIOLATED       no-rearm-after-emergency-landing: after LandNow, never Arm
  [explicit] violated (0.2 ms)
      START
        --[IsBatteryCritical]--> LandNow  (examples/aerial/drone_mission.xml:14, path mission_with_failsafe/failsafe/LandNow)
        --[failure]--> Arm  (examples/aerial/drone_mission.xml:17, path mission_with_failsafe/mission/Arm)
  [nusmv] violated (7.1 ms)
      START
        --[IsBatteryCritical]--> LandNow  (examples/aerial/drone_mission.xml:14, path mission_with_failsafe/failsafe/LandNow)
        --[failure]--> Arm  (examples/aerial/drone_mission.xml:17, path mission_with_failsafe/mission/Arm)
        --[success]--> TakeOff  (examples/aerial/drone_mission.xml:18, path mission_with_failsafe/mission/TakeOff)
        --[success and not IsBatteryOK]--> FlyHome  (examples/aerial/drone_mission.xml:36, path mission_with_failsafe/mission/ReturnToLaunch/Sequence/get_home/FlyHome)
        --[success]--> Land  (examples/aerial/drone_mission.xml:42, path mission_with_failsafe/mission/ReturnToLaunch/Sequence/Land)
        --[success]--> Disarm  (examples/aerial/drone_mission.xml:43, path mission_with_failsafe/mission/ReturnToLaunch/Sequence/Disarm)
        --[success]--> SUCCESS
        (and stays there)
```

Three things to note:

- **The counterexample maps back.** NuSMV prints `state = a1`, `outcome =
  failed`, `c1 = TRUE`. The vertex id gives the action, its stable path and
  its file and line; the outcome and the condition values pick the edge that
  was taken, so the guard can be printed.
- **NuSMV's trace is longer than needed.** An LTL counterexample is an
  infinite run, so NuSMV continues to the end of the tree after the rule is
  already broken at `Arm`. The Python search stops at the violation and
  returns a shortest path.
- **State counts.** The Python model has one state per vertex and outcome.
  NuSMV also counts the values of the checks: 104 = 26 × 2² states for the
  drone, 112 = 28 × 4 for the mobile base, 128 = 32 × 4 for the arm.

### Simplified and raw graphs

The three examples are the same graph in both modes: no two of their edges
join the same vertices with the same outcome, so nothing is merged (23, 25
and 29 edges, 2 checks each, guards of one alternative). Every verdict above
was checked on both.

The mission orchestrator of the test corpus is where the modes differ:

| | Raw | Simplified |
| --- | ---: | ---: |
| Edges | 101 | 34 |
| Checks (booleans in the SMV model) | 15 | 10 |
| Alternatives in the largest guard | 1 | 2 |
| Epochs of the checks | 0 to 2 | 0 to 2 |
| Reachable states, Python model | 10 | 10 |
| Reachable states, NuSMV | 327,680 = 10 × 2¹⁵ | 10,240 = 10 × 2¹⁰ |
| `guards_total` | true | true |
| Python, model and three rules | 13 ms | 0.6 ms |
| NuSMV, per rule | 22 to 27 ms | 9 to 10 ms |

Three rules written for it (one per pattern; two hold, one is violated) got
the same verdict from both back ends in both modes. The Python model is
equal in both modes, state for state. In addition, on 200 random graphs per
test run, simplifying the guards with `beehave.simplify_guards` changes
neither the Python model nor a verdict; this needs no model checker.

### Do the two back ends agree?

Yes, on everything tried:

- the 13 rules above, on the v3 and v4 files;
- three rules on the mission orchestrator, on its raw and its simplified
  graph;
- 1,500 random pairs of a graph and a rule, generated with Hypothesis: one to
  four actions, cycles, guards of up to two alternatives over two conditions,
  one of them also read after a write (a third atom), guards that cannot
  hold, missing edges, and events with and without an outcome. 1,200 of the
  graphs had a guard with two alternatives and 1,254 a check after a write.
  The verdicts were equal on all of them (482 violated), before and after
  simplifying the guards, and NuSMV's `guards_total` invariant matched the
  gaps the Python code found. The test suite runs 150 such pairs when NuSMV
  is installed.

### Run time and size

One run each on a laptop-class machine; treat the numbers as orders of
magnitude. "Three rules" is one rule of each pattern. NuSMV ran with default
options, one process per rule.

| Graph | Actions | Edges | Conditions | Python, model and three rules | NuSMV, per rule |
| --- | ---: | ---: | ---: | ---: | ---: |
| The three examples | 10 to 13 | 23 to 29 | 2 | under 1 ms | 7 to 10 ms |
| Largest tree of the test corpus (a navigation tree with recovery) | 17 | 35 | 0 | 0.4 ms | 9 to 10 ms |
| Synthetic | 50 | 151 | 5 | 2.4 ms | 21 to 32 ms |
| Synthetic | 200 | 601 | 10 | 12 ms | 0.08 to 0.26 s |
| Synthetic | 500 | 1,501 | 10 | 47 ms | 0.28 to 1.9 s |
| Synthetic | 1,000 | 3,001 | 20 | 0.21 s | 0.86 to 7.8 s |
| Synthetic | 1,000 | 3,001 | 60 | 0.20 s | 1.0 to 11 s |
| Synthetic | 2,000 | 6,001 | 20 | 0.77 s | 3.3 s, 5.0 s, and one rule stopped after 60 s |

The synthetic rows were measured before guards could have alternatives and
were not measured again: every edge of those graphs has a guard of one
alternative, which is encoded as before. The first two rows were run again.

The synthetic graphs are chains with back edges and guarded branches. Real
trees in the corpus are far smaller than the point where either back end
struggles: speed does not decide between the routes. The Python check does not
get slower with more conditions, because it only asks whether a guard can
hold. NuSMV was not tuned (variable ordering, bounded model checking).

### Route (b): the drone tree in BehaVerify

BehaVerify does not read BT.CPP XML ([prior art](prior-art.md)), so the drone
example was written by hand in its language:
[`drone_mission.tree`](https://github.com/guilyx/beehave/blob/main/experiments/ltl/behaverify/drone_mission.tree),
86 lines for a 22-node tree. It models what the action graph cannot: every
action may also return `RUNNING`, the two battery checks may change at every
tick, and the failsafe is reactive.

BehaVerify's generator wrote a 485-line SMV model in 0.2 s. NuSMV 2.6.0
checked it in 41 ms, over about 10 million reachable states:

```text
-- specification  G (system.LandNow.active ->  G !system.Arm.active)  is false
-- specification  G (system.Arm.active ->  G !system.LandNow.active)  is false
-- specification ( G !system.TakeOff.active | (!system.TakeOff.active U system.Arm.status = success))  is true
reachable states: 1.01092e+07 (2^23.2692) out of 1.25524e+11 (2^36.8692)
```

The second line is the important one. It is the rule
`no-emergency-landing-once-armed`, which holds on the action graph. On the
tree it is false: the battery turns critical during the mission and the
failsafe takes over.

What this cost, and what a generator would have to solve:

- **Leaf models.** Each action needs a model. Here all ten are "returns
  success, failure or running, freely". Anything more precise is knowledge
  Beehave does not have and a user would have to write.
- **Semantics that do not line up.** `with_true_memory` composites were
  refused ("True memory not yet implemented"), so BT.CPP's `Sequence` and
  `Fallback` became `with_partial_memory`. `RetryUntilSuccessful` has no
  direct counterpart and was left out. Whether these choices match BT.CPP
  exactly was not checked.
- **Counterexamples by tick.** The trace for the second rule is four states
  and about 170 lines: every variable of every node, per stage of the tick.
  Mapping it back to actions and file:line is possible through node names,
  and is real work.
- **Dependencies.** Only BehaVerify's SMV generator was run, with textX,
  Jinja2, py_trees and graphviz installed next to it. The full package also
  asks for onnx, onnxruntime, pandas, matplotlib and pillow.

## Soundness

What a verdict means, in the order of how much it matters.

**1. The graph can be wrong, and then so is the verdict.** The model is the
action graph. Where the walk approximated a node
([ADR 0004](../design/adr/0004-approximate-and-report.md)), the graph is not
the tree:

| Approximation (the diagnostic) | Effect on the graph | Effect on a verdict |
| --- | --- | --- |
| Reactive sequence or fallback, `WhileDoElse`, pipeline sequences: preemption edges not shown | Paths are missing. | "Holds" can be wrong. Shown above with a real rule. |
| Retry, repeat and queue loops folded into a note | Loop edges are missing. | "Holds" can be wrong for rules about order. |
| `Timeout`: failure edges not shown | Paths are missing. | "Holds" can be wrong. |
| Parallel: children shown one after another | Some orders are missing, and the order shown may not be a real one. | Both verdicts can be wrong. |
| "More than N guarded transitions": the rest are not shown | Edges are missing. | "Holds" can be wrong. |

So on a graph with diagnostics, "holds" means "holds on the graph as drawn",
and nothing more. The prototype prints the diagnostics with every run and the
SMV file carries them as `-- NOT EXACT` lines. It does not try to tell which
approximation matters for which rule. A violation found on such a graph is
still worth reading: its witness follows edges the walk did derive, and the
reader can check the path against the tree.

**2. Conditions are free, so "violated" can be a false alarm.** Each check
is a boolean with no meaning. The checker may pick values no robot can see,
such as `IsBatteryCritical` and `IsBatteryOK` at once, or
`is_emergency == true` and `is_emergency == false` together, since scripts are
compared as text. A condition read again after a blackboard write is free to
differ from the first read, whatever was written. Simplifying the guards adds
no such freedom and removes none: it relates two checks only when they are
the same key at the same epoch. This errs on the safe side. On an exact graph:

- "holds" is reliable: the rule holds whatever the conditions do;
- "violated" must be read: the witness shows the condition values it needs,
  and a person decides whether they can happen. A later version could accept
  facts such as "these two conditions exclude each other".

**3. One step is one finished action.** `RUNNING` is not in the model, and an
action that is halted has no outcome. "Every failure is followed by `Land`"
means "`Land` starts", not "the drone has landed", and it assumes actions end.
There is no time: "within ten seconds" cannot be said.

**4. Loops will break response rules.** Today the graphs have no cycles, so
"eventually" only asks where the paths end. When loop edges arrive (FD5), a
retry loop is a path that goes round forever, and every response rule across
it fails unless the check knows the loop is bounded or assumes it is left
eventually. NuSMV has fairness constraints for this; the Python check would
need the equivalent. The prototype reports such a loop as a violation, with
the loop in the witness.

**5. The check itself.** The Python check and NuSMV agree on all cases above.
That supports the three patterns, not more. The `guards_total` invariant
confirms that an edge can always be taken; it held on the three examples.

## Limits of this spike

- Three patterns with the global scope. "Guarded entry" and "safe end" from
  SV2 are not written, though the free-form rules above show the first one
  is expressible.
- BT.CPP XML only at the command line. The graph model is the same for
  py_trees, so nothing in the method depends on the format.
- No way to state assumptions about conditions or loops.
- One hand-written BehaVerify model. No generator, no trace mapping.
- Run times are single runs.

## Not verified

- That the SMV export runs under **nuXmv**. nuXmv documents itself as reading
  NuSMV's language; it was not run, because of its licence.
- That **NuSMV is still maintained**. The binary used was compiled in 2015.
- That **every BehaVerify model runs under NuSMV**. Two did: the tutorial's
  `light_controller.tree` and the drone model. Models with unbounded integers
  or neural networks probably need nuXmv; this was not tried.
- That the hand-written BehaVerify model has **exactly BT.CPP's semantics**.
- That BehaVerify **installs cleanly as a package**: only its generator
  module was run.
- The licences of **Spot, Storm and UPPAAL** beyond what the roadmap and the
  tools' sites state. None was run.
- Whether **`pynusmv`** can be built on current Python versions. PyPI served a
  source archive only for this platform.
- NuSMV's behaviour with tuning options, and on macOS or Windows.

## Recommendation

**Go for a subset, and split it as the roadmap already does (D7).**

| | Decision | Why |
| --- | --- | --- |
| **Phase 4a, SV2** | **Go.** Build the rule patterns as a plain-Python check on the action graph. | Same verdicts as a model checker on everything tested; shortest witnesses; no dependency ([ADR 0005](../design/adr/0005-python-minimal-dependencies.md)); found four real findings in the three examples. |
| **SV13, SMV export** | **Go, small, next to SV2.** Ship it as an output format, and use NuSMV in CI as a second opinion on the Python check. | It is under 200 lines and already works. It gives free-form LTL to those who want it. It must not be sold as "proof": it checks the same graph. |
| **Phase 4b, SV9, BehaVerify export** | **Not now.** Keep it optional and on demand. Look again after Phase 2 and FD5. | It answers questions the graph cannot (preemption, data), and it runs under an LGPL checker. But it needs leaf models from the user, a generator that matches BT.CPP semantics, and trace mapping. With exact reactive edges in the graph (Phase 2), part of its advantage goes away. |
| **SV14, SV15, Storm, UPPAAL** | **No change:** on demand. | Each needs a tree-level export or data the graph does not have. |
| **D5** | **Confirmed as proposed.** Text models, verifiers as optional subprocesses. Default to NuSMV. | NuSMV's LGPL allows commercial use, and it was enough here. |

Two conditions on the "go" for SV2:

1. Every verdict names the approximations it rests on, and a "holds" on a
   graph with diagnostics is worded "holds on the graph as drawn". The roadmap
   already asks for "holds under assumptions"; this spike shows why with a
   concrete wrong "holds".
2. SV2 stays scheduled after Phase 2, as it is. Reporting violations earlier
   is safe; reporting "holds" earlier is not.

## Effort to productise

For one maintainer, in the roadmap's sizes (S up to two weeks, M two to six).

| Item | Size | What is in it |
| --- | --- | --- |
| SV2 core: rule format, the three patterns, witnesses, `beehave check` | S | Mostly a clean rewrite of the prototype, with a stable rule schema and JSON, SARIF and text output. |
| SV2 rest: guarded entry, safe end, scopes, assumptions on conditions, bounded loops, starter rule packs | S to M | The loop handling waits for FD5. |
| "Holds under assumptions": which approximations touch a rule | S | Needs each diagnostic to carry the stable path of its node. |
| SV13: `-f smv`, NuSMV as an optional subprocess, trace mapping, a CI job with NuSMV | S | The prototype covers most of it. |
| SV9: BehaVerify generator, leaf-model format, trace mapping | M to L | Not started. The size depends on how many node types must match exactly. |

SV2 as a whole stays an M, as the roadmap says.

## Follow-up items

1. Give each diagnostic the stable path of the node it is about, so a rule
   can tell whether an approximation lies on its paths.
2. Decide the rule schema with the selectors this spike needed: label, stable
   path, vertex id, node type, outcome.
3. Decide what "eventually" means across a loop before FD5 lands: bounded
   loops, or an explicit assumption in the rule file.
4. Let a rule file state facts about conditions (mutual exclusion,
   implication), to cut false alarms.
5. Add a guards-are-total check to `beehave lint`: it is one small
   enumeration per action and outcome, and needs no model checker.
6. When SV13 is built, add a CI job that installs NuSMV and runs the
   random-graph comparison, so the Python check keeps an independent oracle.
7. Mention in the examples README the two gaps the rules found that it does
   not describe yet: the drone can end in `FAILURE` in the air, and the mobile
   base gives up without replanning.
8. Revisit SV9 after Phase 2 with one real tree and its leaf models.
