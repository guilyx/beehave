<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/guilyx/beehave/main/.branding/logo/lockup-horizontal-dark.svg">
    <img alt="Beehave" src="https://raw.githubusercontent.com/guilyx/beehave/main/.branding/logo/lockup-horizontal.svg" width="360">
  </picture>
</p>

<p align="center">
  Read a robot behavior tree. See the actions it can take, what runs next, and why.
</p>

<p align="center">
  <a href="https://github.com/guilyx/beehave/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/guilyx/beehave/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://guilyx.github.io/beehave/"><img alt="Docs" src="https://github.com/guilyx/beehave/actions/workflows/docs.yml/badge.svg"></a>
  <a href="https://pypi.org/project/beehave-bt/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/beehave-bt"></a>
  <a href="https://pypi.org/project/beehave-bt/"><img alt="Python versions" src="https://img.shields.io/pypi/pyversions/beehave-bt"></a>
  <a href="https://pypi.org/project/beehave-bt/"><img alt="PyPI downloads per month" src="https://img.shields.io/pypi/dm/beehave-bt"></a>
  <a href="https://github.com/guilyx/beehave/blob/main/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/pypi/l/beehave-bt"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/guilyx/beehave"><img alt="OpenSSF Scorecard" src="https://api.scorecard.dev/projects/github.com/guilyx/beehave/badge"></a>
</p>

> **Not the Godot addon.** This Beehave is a static analysis tool for robot behavior trees. It is unrelated to the Beehave addon for the Godot game engine.

<p align="center">
  <a href="https://guilyx.github.io/beehave/guide/operator-view/#the-viewer">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/guilyx/beehave/main/docs/assets/readme/viewer-dark.png">
      <img alt="The Beehave HTML viewer on a drone mission: six phases from Takeoff to Land, the Transit phase open with its action running, and a panel that lists what runs next on success, on failure and when the action is interrupted." src="https://raw.githubusercontent.com/guilyx/beehave/main/docs/assets/readme/viewer-light.png" width="820">
    </picture>
  </a>
</p>

<p align="center">
  <sub>The HTML viewer on <a href="https://github.com/guilyx/beehave/blob/main/examples/aerial/drone_mission.xml">the drone example</a>, with one action marked as running.</sub>
</p>

## What it does

Beehave reads [BehaviorTree.CPP](https://www.behaviortree.dev/) XML (v3 or v4) or a [py_trees](https://github.com/splintered-reality/py_trees) tree. It needs no ROS install, no build and no running robot.

- It lists the actions the robot can take. Control nodes become arrows, and subtrees are inlined.
- For each action, it shows what runs next on success, on failure, and when the action is halted.
- It puts the conditions that pick each path on the arrows.
- It reports every place where the graph is approximate. Nothing is dropped silently.

## Install

```console
$ pip install beehave-bt                # the command and the module are `beehave`
$ pip install 'beehave-bt[py-trees]'    # to read py_trees trees too
```

Beehave needs Python 3.10 or newer.

## Quickstart

Run these from a clone of this repository, or point them at your own tree.

```console
$ beehave graph examples/aerial/drone_mission.xml
START --[IsBatteryCritical]--> LandNow
START --[not IsBatteryCritical]--> Arm
LandNow --[success]--> SUCCESS
LandNow --[failure]--> Arm
LandNow --[halted and not IsBatteryCritical]--> Arm
Arm --[success]--> TakeOff
...

$ beehave lint examples/aerial/drone_mission.xml -q
examples/aerial/drone_mission.xml:14: warning: when LandNow fails, Arm runs next, although it otherwise starts only when not IsBatteryCritical [fall-through BH204]
...

$ beehave graph examples/aerial/drone_mission.xml -c examples/beehave.yaml -f html -o mission.html
```

The first command prints the action graph: 22 nodes become 10 actions and 34 transitions. The second finds a gap: when the emergency landing fails, the drone arms again. The third writes the page shown above. [Getting started](https://guilyx.github.io/beehave/guide/getting-started/) goes through each step.

## Features

| Feature | What you get | Docs |
| --- | --- | --- |
| Action graph | The graph as text, Mermaid, Graphviz DOT, JSON or HTML | [Output formats](https://guilyx.github.io/beehave/guide/output-formats/) |
| Guards | The conditions on each arrow, merged and simplified | [Guards](https://guilyx.github.io/beehave/guide/guards/) |
| Loops, halts, parallels | Retries as arrows back, `halted` arrows under reactive nodes, `Parallel` as a region | [Loops, halted actions and parallel regions](https://guilyx.github.io/beehave/guide/output-formats/#loops-halted-actions-and-parallel-regions) |
| Subtrees | Subtrees inlined across files, `<include>`s and ROS packages | [Subtrees and includes](https://guilyx.github.io/beehave/guide/subtrees/) |
| Operator labels | Plain words for each action and condition, from a YAML file | [Operator labels](https://guilyx.github.io/beehave/guide/configuration/#operator-labels) |
| Phase view | The graph collapsed into mission phases | [The phase view](https://guilyx.github.io/beehave/guide/operator-view/#the-phase-view) |
| HTML viewer | One self-contained page that draws the phase view and takes status events | [The viewer](https://guilyx.github.io/beehave/guide/operator-view/#the-viewer) |
| `beehave diff` | What a change to the tree does to the graph, with an exit code for CI | [Comparing two trees](https://guilyx.github.io/beehave/guide/diff/) |
| `beehave lint` | Unhandled failures, dead branches and fall-throughs | [Finding gaps](https://guilyx.github.io/beehave/guide/lint/) |
| Live status | Node statuses from a runtime turned into action events; `beehave replay` for recorded runs | [Live status](https://guilyx.github.io/beehave/guide/live-status/) |
| Wire format | A compact binary format for action status over a slow link | [Wire format](https://guilyx.github.io/beehave/guide/wire-format/) |
| Python API | `beehave.analyze("mission.xml")` and every step behind it | [Python API](https://guilyx.github.io/beehave/guide/python-api/) |
| MCP server | The graph, the gaps and a diff as tools a coding assistant can call | [Coding assistants (MCP)](https://guilyx.github.io/beehave/guide/mcp/) |
| JSON Schema | A published schema for the JSON document | [The JSON Schema](https://guilyx.github.io/beehave/guide/operator-view/#the-json-schema) |
| Configuration | `beehave.yaml`: custom conditions, presets, labels and lint rules | [Configuration](https://guilyx.github.io/beehave/guide/configuration/) |

The [command line reference](https://guilyx.github.io/beehave/guide/cli/) lists every command and option.

## Supported formats

BehaviorTree.CPP v3 and v4 XML (told apart automatically) and py_trees 2.2 or newer. See [Formats](https://guilyx.github.io/beehave/guide/formats/).

## Status

Beehave is alpha software. While the version is 0.x, a minor release may include breaking changes; the [changelog](https://github.com/guilyx/beehave/blob/main/CHANGELOG.md) lists each one. Custom nodes and the cases a static graph cannot draw are approximated, and each approximation is printed as a warning; [node support](https://guilyx.github.io/beehave/design/walk/#node-support) lists what is exact.

## Learn more

- [Documentation](https://guilyx.github.io/beehave/)
- [Where it helps](https://guilyx.github.io/beehave/guide/where-it-helps/): reviews, CI checks, migrations, and how Beehave differs from editors, renderers and model checkers
- [Examples](https://guilyx.github.io/beehave/guide/examples/): a drone, a mobile robot and a manipulator, each in three formats
- [Design and decisions](https://guilyx.github.io/beehave/design/), [roadmap](https://guilyx.github.io/beehave/design/roadmap/), [prior art](https://guilyx.github.io/beehave/research/prior-art/)

## Contributing

Bug reports with a minimal tree, new node rules and docs fixes are welcome. Start with [CONTRIBUTING.md](https://github.com/guilyx/beehave/blob/main/CONTRIBUTING.md) and the [Code of Conduct](https://github.com/guilyx/beehave/blob/main/CODE_OF_CONDUCT.md). Report security issues privately, as described in [SECURITY.md](https://github.com/guilyx/beehave/blob/main/SECURITY.md).

## License and citation

[Apache-2.0](https://github.com/guilyx/beehave/blob/main/LICENSE). The brand assets in [`.branding/`](https://github.com/guilyx/beehave/blob/main/.branding/README.md) have their own [license](https://github.com/guilyx/beehave/blob/main/.branding/LICENSE.md). To cite Beehave, use [CITATION.cff](https://github.com/guilyx/beehave/blob/main/CITATION.cff).
