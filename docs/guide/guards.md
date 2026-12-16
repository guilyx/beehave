# Guards

A guard is what must hold for a transition to be taken. Beehave collects it
from the conditions the tree checks on the way from one action to the next,
then merges and simplifies what it found.

## What simplifying does

Take a robot that drives when it is charging or its battery is fine, and
does not care whether the door is open:

```xml
<root main_tree_to_execute="Deliver">
  <BehaviorTree ID="Deliver">
    <Sequence>
      <Fallback>
        <IsCharging/>
        <IsBatteryOK/>
      </Fallback>
      <ForceSuccess>
        <IsDoorOpen/>
      </ForceSuccess>
      <Drive/>
    </Sequence>
  </BehaviorTree>
  <TreeNodesModel>
    <Condition ID="IsCharging"/>
    <Condition ID="IsBatteryOK"/>
    <Condition ID="IsDoorOpen"/>
  </TreeNodesModel>
</root>
```

There are four ways through the tree to `Drive`. The walk finds each of them,
and `--raw-guards` shows them as they are:

```console
$ beehave graph deliver.xml --raw-guards
START --[IsCharging and IsDoorOpen]--> Drive
START --[IsCharging and not IsDoorOpen]--> Drive
START --[not IsCharging and IsBatteryOK and IsDoorOpen]--> Drive
START --[not IsCharging and IsBatteryOK and not IsDoorOpen]--> Drive
START --[not IsCharging and not IsBatteryOK]--> FAILURE
Drive --[success]--> SUCCESS
Drive --[failure]--> FAILURE
```

By default Beehave merges the edges that join the same two boxes with the
same outcome, and simplifies the guard of the one that is left:

```console
$ beehave graph deliver.xml
START --[IsCharging or IsBatteryOK]--> Drive
START --[not IsCharging and not IsBatteryOK]--> FAILURE
Drive --[success]--> SUCCESS
Drive --[failure]--> FAILURE
```

- `A and B` together with `A and not B` is `A`: `IsDoorOpen` decides
  nothing, so it is gone.
- `A` together with `not A and B` is `A or B`.
- A guard that always holds disappears: the arrow has no guard.
- No term and no alternative of the result can be dropped: it is as short as
  it gets without rewriting it another way.

The simplified guards say exactly what the raw ones say. For any values of
the checks, the same single edge leaves each action.

## How a guard is written

A guard is a list of alternatives; each alternative is a list of checks that
must all hold. After an outcome, several alternatives go in parentheses. Two
lines from a patrol tree that stops for an obstacle, or when it is lost
without GPS:

```text
Drive --[failure and (IsObstacle or (IsLost and not IsGpsOK))]--> Stop
Drive --[failure and ((not IsObstacle and not IsLost) or (not IsObstacle and IsGpsOK))]--> FAILURE
```

The checks of an alternative are in the order the tree makes them. The JSON
output has the same structure ([Output formats](output-formats.md#json)).

## What counts as one check

A wrong arrow is worse than a long guard, so Beehave only combines checks it
knows to be the same. Two checks are the same when they have the same
condition key and nothing was written to the blackboard between them.

| These are | Because |
| --- | --- |
| **one check:** `IsBatteryOK` at two places in the tree, same ports | A condition gives the same answer twice in a row. |
| **two checks:** `IsAt goal="A"` and `IsAt goal="B"` | The ports are part of the key. |
| **two checks:** the scripts `ready` and `!ready`, or `mode == 1` and `mode == 2` | Beehave does not read scripts. It does not know that one is the opposite of the other, or that both cannot hold. |
| **two checks:** two `WasEntryUpdated` nodes on one entry | Each node remembers what it saw last. |
| **two checks:** the results of two bookkeeping actions | Each is its own run of an action. |
| **two checks:** `IsDoorOpen`, a `Script` or `SetBlackboard` or a bookkeeping action, then `IsDoorOpen` again | The write may change what the condition reads. |

So a guard such as `ready or !ready`, or `IsDoorOpen and not IsDoorOpen`, is
not a mistake and is not simplified away: the first is two scripts, the
second is the door checked before and after something was written. In the
JSON output each term has an `epoch`, the number of writes before the check,
which tells the two `IsDoorOpen` apart.

## Large guards

Simplifying can take long when one guard combines many different checks.
When the ways between two boxes check more than 16 different things, Beehave
leaves those edges as the walk found them and says so:

```text
beehave: info: the 18 transitions from 'START' to 'FAILURE' check 18 conditions, more than 16; their guards are not simplified [guard-not-simplified]
```

Every other edge of the graph is still simplified. From Python,
`beehave.analyze(..., max_guard_atoms=24)` raises the cap.

## The raw graph

`--raw-guards` (or `simplify=False` in Python) gives one edge per way through
the tree, with the checks made on that way, in order. Use it to see which
branch of the tree an edge comes from, or to compare with what Beehave
printed before guards were simplified. `beehave stats` and `beehave diff`
take it too. A graph hash is only comparable with one made in the same mode.

How this was decided:
[ADR 0016](../design/adr/0016-simplified-guards.md).
