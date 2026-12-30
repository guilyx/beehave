# Coding assistants (MCP)

`beehave mcp` serves Beehave's analysis over the [Model Context
Protocol](https://modelcontextprotocol.io), so a coding assistant can read the
tree it is editing instead of guessing what the XML does. The tools only read:
Beehave never edits a tree, and the server writes nothing.

It needs the `mcp` extra, and so Python 3.11 or newer:

```console
$ pip install 'beehave-bt[mcp]'
$ beehave mcp --root .
```

The server speaks over standard input and output, so a client starts it; you
do not run it yourself. With Claude Code:

```console
$ claude mcp add beehave -- beehave mcp --root .
```

Other clients take the same command in a JSON file:

```json
{
  "mcpServers": {
    "beehave": {
      "command": "beehave",
      "args": ["mcp", "--root", "/path/to/your/robot_ws"]
    }
  }
}
```

## The folder it may read

`--root` is the only folder the tools open, and they refuse any path that
leaves it, including one reached through `..` or a symlink. Point it at the
repository that holds your trees. Paths given to the tools are relative to it:

```text
analyze_tree(files=["behavior_trees/mission.xml"])
```

The server reads `beehave.yaml` from the root as well, so custom conditions
and [operator labels](configuration.md#operator-labels) work the same as on
the command line.

## The tools

| Tool | Answers with |
| --- | --- |
| `list_trees` | The tree IDs the files define, and which is the main tree. |
| `analyze_tree` | The [`beehave.action-graph` document](operator-view.md#the-json-schema): actions, transitions, guards, parallel regions, diagnostics. |
| `after_failure` | What runs when one action fails, and under which conditions. |
| `lint_tree` | The [gap report](lint.md): unhandled failures, dead branches, fall-throughs. |
| `diff_trees` | What an edit [changed](diff.md) in the action graph. |

Each one takes `files` (or `old` and `new`) and an optional `tree`, and
answers with the JSON the matching command writes. `after_failure` is the one
answer with no document of its own: it is a tool's reply, not a format other
tools should depend on.

```json
{
  "tree": "DroneMission",
  "action": {
    "id": "a6",
    "kind": "action",
    "label": "FlyHome",
    "type": "FlyHome",
    "ports": { "home": "{home_position}" },
    "subtrees": ["ReturnToLaunch"],
    "location": { "file": "examples/aerial/drone_mission.xml", "line": 36 },
    "operator": { "label": "Flying home", "phase": "Return", "kind": "motion" }
  },
  "outcome": "failure",
  "transitions": [
    { "from": "a6", "to": "a7", "outcome": "failure", "branch": null, "guard": [] }
  ]
}
```

An empty `transitions` list is the answer worth looking for: nothing runs when
that action fails, so the tree ends there.

## What it does not do

The server reads files. It does not connect to a running robot — for that, see
[live status](live-status.md) — and it never proposes or makes an edit to a
tree. A tree Beehave cannot read is reported with its own message, so the
assistant sees the parse error rather than a tool that merely failed.
