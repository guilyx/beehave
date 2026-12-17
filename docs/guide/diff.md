# Comparing two trees

`beehave diff` compares the action graphs of two versions of a tree: which
actions and transitions a change adds, removes or alters. It reads the two
trees and nothing else.

```xml
<!-- old.xml -->
<Sequence>
  <IsReady/>
  <Arm/>
  <TakeOff altitude="10"/>
  <Fallback name="work">
    <Survey/>
    <ReturnHome/>
  </Fallback>
</Sequence>

<!-- new.xml -->
<Sequence>
  <IsReady/>
  <Sequence name="prepare">
    <Arm/>
    <CheckMotors/>
  </Sequence>
  <TakeOff altitude="15"/>
  <Fallback name="work">
    <Survey/>
    <Land/>
  </Fallback>
</Sequence>
```

```console
$ beehave diff old.xml new.xml        # with IsReady listed under conditions
> action Sequence/Arm moved to Sequence/prepare/Arm
+ action Sequence/prepare/CheckMotors
+ action Sequence/work/Land
- action Sequence/work/ReturnHome
~ action Sequence/TakeOff: ports {altitude=10} -> {altitude=15}
+ Sequence/prepare/Arm --[success]--> Sequence/prepare/CheckMotors
+ Sequence/prepare/CheckMotors --[success]--> Sequence/TakeOff
+ Sequence/prepare/CheckMotors --[failure]--> FAILURE
+ Sequence/work/Land --[success]--> SUCCESS
+ Sequence/work/Land --[failure]--> FAILURE
+ Sequence/work/Survey --[failure]--> Sequence/work/Land
- Sequence/prepare/Arm --[success]--> Sequence/TakeOff
- Sequence/work/ReturnHome --[success]--> SUCCESS
- Sequence/work/ReturnHome --[failure]--> FAILURE
- Sequence/work/Survey --[failure]--> Sequence/work/ReturnHome
transitions: 6 of 10 kept, 12 now; precision 0.50, recall 0.60, F1 0.55
```

| Line | Meaning |
| --- | --- |
| `+ action`, `- action` | An action only the new, or only the old, graph has. |
| `~ action` | An action in both whose label, type, ports, notes or subtrees changed. A parallel region is compared like an action; its thresholds are its notes. |
| `> action … moved to …` | An action whose path changed and nothing else. A move alone is not a change. |
| `+ A --[…]--> B`, `- …` | A transition only one graph has. The outcome can be `halted`, and `branch 1`, `branch 2`… for an edge that starts a branch of a parallel region. |
| `~ A --> B: guard - […]`, `guard + […]` | A step in both graphs whose guards changed. A guard with several alternatives (`A or B`) is compared one alternative at a time: each line is one alternative that went or came. |
| `! X became reachable`, `became unreachable` | An action or an end that one graph reaches from `START` and the other does not. |
| `transitions:` | The transition score, below. |

## How actions are matched

Actions are matched by their [stable path](node-ids.md#paths), never by the
display ids `a1`, `a2`… or the runtime ids, which shift whenever a node is
added above them. Renaming a node or moving it changes its path. When one
action is gone and one is new with exactly the same content (label, type,
ports, notes and subtrees), the diff reports a move and names the action by
its new path everywhere else; when several could pair up, it reports them as
removed and added. Guard terms are matched by their condition key.

A check that belongs to one node has that node's path in its key: the count
of a loop is `RetryUntilSuccessful@mission/survey/RetryUntilSuccessful#3`.
When a node above the loop is removed or renamed, the loop's path changes
with the paths of the actions below it. The moved actions tell the diff
where the loop went, so its count is still the same check, and
`fewer than 3 attempts failed` is not reported as a guard removed and added.
As for actions, this is only done when it is unambiguous: the check's old
key is gone and its new key is new.

Both graphs have [simplified guards](guards.md) unless you pass
`--raw-guards`, which compares one edge per way through each tree. When a
step is in both graphs and one only gains an alternative, the new
alternative shows as a transition added (`+ A --[…]--> B`).

## The transition score

The old graph is the reference. A transition here is a step, source, outcome
and target, without its guard:

- **precision**: the share of the new graph's transitions the old graph has;
- **recall**: the share of the old graph's transitions the new graph keeps;
- **F1**: their harmonic mean.

Two identical graphs score 1, and so do two empty ones.

## Formats and CI

`-f markdown` writes a summary table and the changes as lists, for a
pull-request comment. `-f json` writes a document (schema
`beehave.graph-diff`, version 1) with the same content and both graph hashes.

The diff and the [graph hash](output-formats.md#hashes) do not compare the
same thing. The diff matches actions by path and compares a guard as a set
of terms; the hash is over the graph as printed, and also reads the order
of the actions, of the transitions and of the checks in a guard. Two trees
that make the same two checks in the other order are "no change" with two
hashes. The diff says so, in one line, instead of leaving two different
hashes next to an empty result:

```text
no change
note: the graph hashes differ: the hash also reads the order of the actions, of the transitions and of the checks in a guard, which this diff does not compare
```

In JSON this is `"only_hash_differs": true` next to `"changed": false`
(`GraphDiff.only_hash_differs` in Python). It does not change the exit
code: `--exit-code` is about `changed`.
`--exit-code` exits with 3 when the graphs differ, so a CI job can flag a
behaviour change:

```console
$ git show main:trees/mission.xml > /tmp/base.xml
$ beehave diff /tmp/base.xml trees/mission.xml -f markdown -o graph-diff.md --exit-code
```

The tree may come from someone else's pull request, and the comment is posted
under your bot's name. So every name from a tree is written as a code span
that nothing inside it can end, and line breaks and control characters in a
name are written out (`\n`). A tree cannot put a heading, a link, an image,
HTML or an `@mention` in the comment: GitHub leaves code spans alone.
What a name can still do is read like a sentence, inside its code span.

`-t` picks the tree in both, and `-c` and `--package` work like in
`beehave graph`: the config applies to both sides. Operator labels from the
config's [ontology](configuration.md#operator-labels) are not compared: the
diff is about what the tree does, and it names actions the way the tree does.

In a CI job that checks pull requests, pass `-c` with the config of the
base branch (for example `git show origin/main:beehave.yaml > base.yaml`,
then `-c base.yaml`: next to the original, so that relative package folders
still resolve). Without `-c`, Beehave reads `./beehave.yaml` from
the checkout, and that file is part of the pull request: it can turn actions
into conditions or into `bookkeeping`, so that a change of behaviour does not
show in the graph, or point a package at other files.

From Python:

```python
import beehave

result = beehave.diff_graphs(beehave.analyze("old.xml").graph, beehave.analyze("new.xml").graph)
print(result.to_markdown())
print(result.score.f1, result.changed)
```
