"""The ticking machine (ADR 0021): run a tree tick by tick, and follow its graph.

``Machine`` runs a tree the way a runtime does: actions take time, loops go
round, reactive nodes check again on every tick and halt what runs, the
branches of a ``Parallel`` run side by side. It writes a log of what started,
ended and was halted. ``Follower`` moves through an action graph along that
log, one token per thing that runs, and fails when the graph has no edge for
a step, or more than one.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from beehave.graph import FAILURE, START, SUCCESS, ActionGraph, Outcome, VertexKind
from beehave.ids import node_refs
from beehave.logic import assignments
from beehave.model import Node, NodeKind, Semantics
from beehave.walk import build_graph

if TYPE_CHECKING:
    from collections.abc import Iterator

    from beehave.flatten import FlatTree

MAX_TICKS = 24
MAX_STEPS = 500
"""The most transitions a follower takes between two events of a log. The
trees have a handful of regions; a graph that needs more goes round."""

SAME_TICK, NEXT_TICK_WHEN_IDLE, NEXT_TICK = "same tick", "next tick when idle", "next tick"
LOOPS = (SAME_TICK, NEXT_TICK_WHEN_IDLE, NEXT_TICK)
"""How a loop goes round: BT.CPP v3, BT.CPP v4 and py_trees."""

RUNNING, DONE, FAILED = "running", "success", "failure"
_Path = tuple[int, ...]


@dataclass(frozen=True)
class World:
    """Everything the tree does not decide.

    Attributes:
        conditions: What each condition answers, tick by tick; the last entry
            holds for every later tick.
        scripts: For each action, how many ticks it runs and whether it
            succeeds, for each time it is started, in turn.
        loops: How a loop goes round (see :data:`LOOPS`).
    """

    conditions: tuple[dict[str, bool], ...]
    scripts: tuple[tuple[tuple[int, bool], ...], ...]
    loops: str


@dataclass
class Machine:
    """Ticks a tree the way BT.CPP does, and logs what happens.

    The log holds ``("tick",)``, ``("check", path, key, answer)``,
    ``("start", action)``, ``("end", action, succeeded)``,
    ``("halt", action, path of the node that halted it)`` and, last,
    ``("result", status)``. Actions are numbered in document order.
    """

    flat: FlatTree
    world: World
    log: list[tuple[Any, ...]] = field(default_factory=list)
    state: dict[_Path, Any] = field(default_factory=dict)
    running: set[_Path] = field(default_factory=set)
    started: dict[_Path, int] = field(default_factory=dict)
    now: int = 0

    def __post_init__(self) -> None:
        self.refs = node_refs(self.flat)
        self.actions = {path: n for n, path in enumerate(action_paths(self.flat.root))}

    def run(self) -> list[tuple[Any, ...]]:
        status = RUNNING
        for self.now in range(MAX_TICKS):
            self.log.append(("tick",))
            status = self.tick(self.flat.root, ())
            if status != RUNNING:
                break
        self.log.append(("result", status))
        return self.log

    def tick(self, node: Node, path: _Path) -> str:
        status = self._tick(node, path)
        if status == RUNNING:
            self.running.add(path)
        else:
            self.running.discard(path)
        return status

    def halt(self, node: Node, path: _Path, origin: _Path) -> None:
        # Only a node that is running is halted; one that ended keeps what it
        # remembers (a memory sequence, the child that failed).
        if path not in self.running:
            return
        self.running.discard(path)
        self.state.pop(path, None)
        if path in self.actions:
            self.log.append(("halt", self.actions[path], origin))
        for index, child in enumerate(node.children):
            self.halt(child, (*path, index), origin)

    def halt_children(self, node: Node, path: _Path, keep: int | None = None) -> None:
        for index, child in enumerate(node.children):
            if index != keep:
                self.halt(child, (*path, index), path)

    def check(self, path: _Path, key: str, answer: bool) -> bool:
        self.log.append(("check", path, key, answer))
        return answer

    def _tick(self, node: Node, path: _Path) -> str:
        sem, children = node.semantics, node.children
        if node.kind is NodeKind.CONDITION:
            answers = self.world.conditions[min(self.now, len(self.world.conditions) - 1)]
            return DONE if self.check(path, f"{node.type}()", answers[node.type]) else FAILED
        if sem is Semantics.ALWAYS_SUCCESS:
            return DONE
        if sem is Semantics.ALWAYS_FAILURE:
            return FAILED
        if node.kind is NodeKind.ACTION:
            return self._action(path)
        if sem in (Semantics.SEQUENCE, Semantics.SEQUENCE_WITH_MEMORY, Semantics.FALLBACK):
            return self._composite(node, path)
        if sem in (Semantics.REACTIVE_SEQUENCE, Semantics.REACTIVE_FALLBACK):
            stop = FAILED if sem is Semantics.REACTIVE_SEQUENCE else DONE
            for index, child in enumerate(children):
                status = self.tick(child, (*path, index))
                if status == RUNNING:
                    self.halt_children(node, path, keep=index)
                    return RUNNING
                if status == stop:
                    self.halt_children(node, path)
                    return stop
            return DONE if stop == FAILED else FAILED
        if sem is Semantics.IF_THEN_ELSE:
            return self._if_then_else(node, path)
        if sem in (Semantics.RETRY, Semantics.REPEAT):
            return self._loop(node, path)
        if sem is Semantics.PARALLEL:
            return self._parallel(node, path)
        if sem is Semantics.LOOP_UNTIL_FLAG:
            # The flag is a blackboard entry; here it follows the condition
            # of the same name. It is read before each tick of the child.
            flag = node.ports[node.options["flag_port"]].strip("{}")
            answers = self.world.conditions[min(self.now, len(self.world.conditions) - 1)]
            if self.check(path, flag, answers[flag]):
                self.halt_children(node, path)
                return DONE if node.options["exit"] == "success" else FAILED
        status = self.tick(children[0], (*path, 0))
        if status == RUNNING:
            return RUNNING
        if sem is Semantics.UNTIL_SUCCESS:
            return RUNNING if status == FAILED else DONE  # it is ticked again next tick
        if sem is Semantics.LOOP_UNTIL_FLAG:
            return RUNNING if status == DONE else FAILED
        if sem is Semantics.KEEP_RUNNING_UNTIL_FAILURE:
            return RUNNING if status == DONE else FAILED  # it is ticked again next tick
        if sem is Semantics.INVERTER:
            return FAILED if status == DONE else DONE
        return DONE if sem is Semantics.FORCE_SUCCESS else FAILED

    def _action(self, path: _Path) -> str:
        action = self.actions[path]
        if path not in self.state:
            script = self.world.scripts[action]
            count = self.started.get(path, 0)
            self.started[path] = count + 1
            self.state[path] = list(script[count % len(script)])
            self.log.append(("start", action))
            return RUNNING
        left = self.state[path]
        left[0] -= 1
        if left[0] > 0:
            return RUNNING
        del self.state[path]
        self.log.append(("end", action, left[1]))
        return DONE if left[1] else FAILED

    def _composite(self, node: Node, path: _Path) -> str:
        stop = DONE if node.semantics is Semantics.FALLBACK else FAILED
        remembers = (
            node.semantics is Semantics.SEQUENCE_WITH_MEMORY and self.world.loops != NEXT_TICK
        )
        for index in range(self.state.pop(path, 0), len(node.children)):
            status = self.tick(node.children[index], (*path, index))
            if status == RUNNING or (status == stop and remembers):
                self.state[path] = index  # where it resumes
            if status in (RUNNING, stop):
                return status
        return FAILED if stop == DONE else DONE

    def _if_then_else(self, node: Node, path: _Path) -> str:
        chosen = self.state.pop(path, 0)
        if chosen == 0:
            status = self.tick(node.children[0], (*path, 0))
            if status == RUNNING:
                return RUNNING
            if status == FAILED and len(node.children) == 2:
                return FAILED
            chosen = 1 if status == DONE else 2
        status = self.tick(node.children[chosen], (*path, chosen))
        if status == RUNNING:
            self.state[path] = chosen
        return status

    def _loop(self, node: Node, path: _Path) -> str:
        retry = node.semantics is Semantics.RETRY
        port = "num_attempts" if retry else "num_cycles"
        bound = int(node.ports[port])
        goes_on, leaves = (FAILED, DONE) if retry else (DONE, FAILED)
        count = self.state.pop(path, 0)
        child = (*path, 0)
        while bound == -1 or count < bound:
            idle = child not in self.running
            status = self.tick(node.children[0], child)
            if status == RUNNING:
                self.state[path] = count
                return RUNNING
            if status == leaves:
                return leaves
            count += 1
            more = bound == -1 or count < bound
            if bound != -1:
                self.check(path, f"{node.type}@{self.refs[path].path}#{bound}", more)
            # BT.CPP v3 never returns here; an endless loop over a child that
            # ends at once would hang it, so that case waits a tick as well.
            waits = self.world.loops == NEXT_TICK or (
                idle and (self.world.loops == NEXT_TICK_WHEN_IDLE or bound == -1)
            )
            if more and waits:
                self.state[path] = count
                return RUNNING
        return goes_on

    def _parallel(self, node: Node, path: _Path) -> str:
        count = len(node.children)
        succeed = int(node.ports["success_threshold"])
        succeed = succeed + count + 1 if succeed < 0 else succeed
        fail = int(node.ports["failure_threshold"])
        ended: dict[int, str] = self.state.setdefault(path, {})
        successes = failures = 0
        for index, child in enumerate(node.children):
            status = ended[index] if index in ended else self.tick(child, (*path, index))
            if status != RUNNING:
                ended[index] = status
            successes += status == DONE
            failures += status == FAILED
            result = None
            if status == DONE and successes == succeed:
                result = DONE
            if status == FAILED and (failures == fail or failures > count - succeed):
                result = FAILED
            if result is not None:
                del self.state[path]
                self.halt_children(node, path)
                return result
        return RUNNING


def action_paths(root: Node) -> list[_Path]:
    """The tree paths of the actions that become vertices, in document order."""
    found: list[_Path] = []

    def visit(node: Node, path: _Path) -> None:
        if node.kind is NodeKind.ACTION and node.semantics is Semantics.CUSTOM:
            found.append(path)
        for index, child in enumerate(node.children):
            visit(child, (*path, index))

    visit(root, ())
    return found


@dataclass
class Token:
    """Where the graph says one thread of execution is.

    Attributes:
        scope: The tree path of the branch it runs (``()`` at the top).
        parent: The token at the parallel region it is a branch of.
        at: The action or region it is at, or the terminal it reached.
        started: For an action: whether the tree has started it.
        leaving: The transition it has yet to take: source, outcome, branch.
        since: Checks logged after this position decide that transition.
        arrived: The log position of the event that brought it where it is.
        starts: How many actions the tree started at this token.
        promised: An action the graph says it starts, and ``starts`` at that time.
        children: At a region: one token per branch.
        ended: For a branch: how it ended.
    """

    scope: _Path
    parent: Token | None = None
    at: str | None = None
    started: bool = False
    leaving: tuple[str, Outcome | None, int | None] | None = None
    since: int = -1
    arrived: int = -1
    starts: int = 0
    promised: tuple[str, int] | None = None
    children: list[Token] = field(default_factory=list)
    ended: Outcome | None = None

    def walk(self) -> Iterator[Token]:
        yield self
        for child in self.children:
            yield from child.walk()


class Follower:
    """Checks a :class:`Machine` log against an action graph."""

    def __init__(self, graph: ActionGraph, flat: FlatTree) -> None:
        self.graph = graph
        self.vertices = [v.id for v in graph.actions]
        self.kinds = {v.id: v.kind for v in graph.vertices}
        self.action_paths = action_paths(flat.root)
        tree_paths = {ref.path: path for path, ref in node_refs(flat).items()}
        self.region_paths = {
            v.id: tree_paths[v.node.path]
            for v in graph.vertices
            if v.kind is VertexKind.PARALLEL and v.node is not None
        }
        self.regions = {region.id: region for region in graph.regions}
        self.root = Token((), leaving=(START, None, None))
        self.checks: list[tuple[int, _Path, str, bool]] = []
        self.to_halt: set[int] = set()
        self.early: dict[int, int] = {}
        self.tick_start = -1
        self.position = 0
        self.steps = 0

    # ------------------------------------------------------------- the log ---

    def follow(self, log: list[tuple[Any, ...]]) -> None:
        for position, event in enumerate(log):
            kind = event[0]
            self.position = position
            self.steps = 0
            if kind == "check":
                self.checks.append((position, *event[1:]))
                continue
            self.settle()
            if kind == "start":
                action = event[1]
                if self.advance(event, lambda a=action: self.find(a, started=False) is not None):
                    token = self.find(action, started=False)
                    assert token is not None
                    token.started, token.arrived, token.starts = True, position, token.starts + 1
                else:
                    # A reactive node starts an action before it halts the
                    # one that ran: the halted edge has to lead here.
                    self.early[action] = position
            elif kind == "end":
                token = self.find(event[1], started=True)
                assert token is not None, f"a{event[1] + 1} ends, but the graph is not there"
                self.leave(token, Outcome.SUCCESS if event[2] else Outcome.FAILURE, position)
            elif kind == "halt":
                self.halt(event)
            else:
                status = event[1] if kind == "result" else RUNNING
                if status != RUNNING:
                    reached = self.advance(event, lambda s=status: self.root.at == s)
                    assert reached, f"the tree ended in {status}, the graph is at {self.root}"
                self.end_of_tick(position)
                if kind == "result" and status == RUNNING:
                    assert self.root.at not in (SUCCESS, FAILURE), "the graph ended too early"

    def end_of_tick(self, position: int) -> None:
        assert not self.to_halt, f"the tree did not halt {self.to_halt}"
        assert not self.early, f"the tree started {self.early}; no edge leads there"
        for token in self.root.walk():
            if token.promised is not None:
                target, starts = token.promised
                kept = token.at == target and token.starts > starts
                assert kept, f"the graph leads to {target}; the tree did not start it"
                token.promised = None
            if token.leaving is not None:
                # An edge that matches now is one the tree takes by the next
                # tick at the latest (a loop may wait one tick before it
                # starts its child again). A branch is another matter: an
                # earlier one may end the region before it starts.
                matching = self.matching(token) if token.leaving[2] is None else []
                if matching and self.kinds[matching[0].target] is VertexKind.ACTION:
                    token.promised = (matching[0].target, token.starts)
                continue
            if token.at is None or token.at in (SUCCESS, FAILURE):
                continue
            if token.arrived >= self.tick_start:
                continue
            # It ran through the whole tick: no halted edge may have held.
            answers = self.answers(token, self.tick_start, position)
            held = [e for e in self.edges(token.at, Outcome.HALTED, None) if _holds(e, answers)]
            assert not held, f"{token.at} kept running although a halted edge held"
        self.tick_start = position

    # --------------------------------------------------------- transitions ---

    def edges(self, source: str, outcome: Outcome | None, branch: int | None) -> list[Any]:
        return [
            e for e in self.graph.outgoing(source) if e.outcome == outcome and e.branch == branch
        ]

    def answers(self, token: Token, after: int, before: int | None = None) -> dict[str, bool]:
        """The last answer to each check made in the token's scope between two log positions."""
        return {
            key: answer
            for position, path, key, answer in self.checks
            if position > after
            and path[: len(token.scope)] == token.scope
            and (before is None or position < before)
        }

    def matching(self, token: Token) -> list[Any]:
        """The edges of the token's transition whose guards hold; at most one may."""
        assert token.leaving is not None
        answers = self.answers(token, token.since)
        matching = [e for e in self.edges(*token.leaving) if _holds(e, answers)]
        assert len(matching) <= 1, f"{len(matching)} edges match out of {token.leaving[0]}"
        return matching

    def take(self, token: Token) -> bool:
        matching = self.matching(token)
        if matching:
            # Between two events of the log the graph may take a few steps,
            # through regions and the ends of their branches, and then it
            # must come to rest. A graph that does not would hang the test.
            self.steps += 1
            assert self.steps <= MAX_STEPS, (
                f"the graph goes round without running an action: {MAX_STEPS} transitions "
                f"since the last event of the log, the last out of {token.leaving}"
            )
            self.arrive(token, matching[0].target)
        return bool(matching)

    def alive(self) -> list[Token]:
        return list(self.root.walk())

    def settle(self) -> None:
        """Take every transition out of an action or a region that the checks so far decide."""
        progress = True
        while progress:
            progress = False
            for token in self.alive():
                leaving = token.leaving
                if leaving is not None and leaving[2] is None and token in self.alive():
                    progress = self.take(token) or progress

    def advance(self, event: tuple[Any, ...], goal: Any) -> bool:
        """Start branches, in order, until ``goal`` holds; say whether it does.

        The branches of a region start in order, and the tree may stop before
        the later ones (when the region ends first, or when it waits a tick),
        so a branch is started only when something the tree did calls for it.
        """
        while True:
            self.settle()
            if goal():
                return True
            starting = (t for t in self.alive() if t.leaving is not None and self.matching(t))
            token = next(starting, None)
            if token is not None:
                self.take(token)
            elif not self.close_regions(event):
                return False

    def leave(self, token: Token, outcome: Outcome, since: int) -> None:
        assert token.at is not None
        token.leaving, token.since, token.children = (token.at, outcome, None), since, []

    def arrive(self, token: Token, target: str) -> None:
        # The checks since its last event stay the ones that count: a branch
        # that ends without an event is decided by the checks before it.
        kind, position = self.kinds[target], token.since
        token.leaving, token.at, token.started, token.arrived = None, target, False, position
        if kind is VertexKind.ACTION and self.vertices.index(target) in self.early:
            token.started, token.arrived = True, self.early.pop(self.vertices.index(target))
            token.starts += 1
        if kind is VertexKind.PARALLEL:
            path = self.region_paths[target]
            token.children = [
                Token((*path, branch), token, leaving=(target, None, branch), since=position)
                for branch in range(self.regions[target].branches)
            ]
        elif kind in (VertexKind.BRANCH_SUCCESS, VertexKind.BRANCH_FAILURE):
            assert token.parent is not None
            assert token.parent.at == self.graph.vertex(target).region, "the wrong region's end"
            token.at = None
            token.ended = Outcome.SUCCESS if kind is VertexKind.BRANCH_SUCCESS else Outcome.FAILURE
            self.count(token.parent, upto=token.parent.children.index(token))

    # ------------------------------------------------------------- regions ---

    def count(self, token: Token, upto: int | None = None) -> bool:
        """End the region at ``token`` if its thresholds are met; say whether it ended.

        The Parallel counts its children in order on every tick. When branch
        ``upto`` has just ended, the ones before it had their turn, and the
        ones after it count as far as they ended earlier: the first one still
        running has yet to be ticked. ``None`` counts them all.
        """
        assert token.at is not None
        region = self.regions[token.at]
        successes = failures = 0
        outcome = None
        for index, branch in enumerate(token.children):
            if upto is not None and index > upto and branch.ended is None:
                break
            successes += branch.ended is Outcome.SUCCESS
            failures += branch.ended is Outcome.FAILURE
            if region.waits_for_all:
                continue
            if branch.ended is Outcome.SUCCESS and successes >= region.success:
                outcome = Outcome.SUCCESS
            elif branch.ended is Outcome.FAILURE and failures >= region.failure:
                outcome = Outcome.FAILURE
            if outcome is not None:
                break
        if region.waits_for_all and successes + failures == region.branches:
            outcome = Outcome.FAILURE if failures >= region.failure else Outcome.SUCCESS
        if outcome is None:
            return False
        self.to_halt |= self.running(token)
        ended = [branch.arrived for branch in token.children if branch.ended is not None]
        self.leave(token, outcome, max(ended))
        return True

    def close_regions(self, event: tuple[Any, ...]) -> bool:
        """End a region the tree has finished counting when ``event`` is logged, if one is due."""
        for token in self.alive():
            region = self.region_paths.get(token.at or "")
            if region is None or token.leaving is not None:
                continue
            if self.counted(region, event) and self.count(token):
                return True
        return False

    def counted(self, region: _Path, event: tuple[Any, ...]) -> bool:
        """Whether the tree is done counting the region's children when ``event`` is logged.

        It is at the end of a tick, when the region halts its own children,
        and when something happens outside the region.
        """
        if event[0] in ("tick", "result") or (event[0] == "halt" and event[2] == region):
            return True
        outside: bool = self.action_paths[event[1]][: len(region)] != region
        return outside

    def running(self, token: Token) -> set[int]:
        return {
            self.vertices.index(t.at)
            for t in token.walk()
            if t.at is not None and t.started and t.leaving is None
        }

    # --------------------------------------------------------------- halts ---

    def find(self, action: int, *, started: bool) -> Token | None:
        vertex = self.vertices[action]
        for token in self.root.walk():
            if token.at == vertex and token.leaving is None and token.started == started:
                return token
        return None

    def halt(self, event: tuple[Any, ...]) -> None:
        _, action, origin = event
        if action not in self.to_halt and origin in self.region_paths.values():
            # A region that ends halts what still runs in it.
            self.advance(event, lambda: action in self.to_halt)
        if action in self.to_halt:
            self.to_halt.discard(action)
            return
        token = self.find(action, started=True)
        assert token is not None, f"a{action + 1} is halted, but the graph is not there"
        # The halted vertex is the outermost one below the node that halts:
        # the action itself, or the parallel region it is in.
        while token.parent is not None and origin[: len(token.scope)] != token.scope:
            token = token.parent
        self.to_halt |= self.running(token) - {action}
        # The checks that halt it were made earlier in this tick.
        self.leave(token, Outcome.HALTED, self.tick_start)
        # What the reactive node started before it halted this one is where
        # the halted edge leads: an action, or the branches of a region.
        self.advance(event, lambda: not self.early)


def _holds(edge: Any, answers: dict[str, bool]) -> bool:
    """Whether the edge's guard holds whatever the checks the tree did not make would answer.

    On the walk's own edges that means every term got the answer it needs. A
    simplified guard may name a check the tree skipped on this way through;
    it must then hold both ways.
    """
    open_keys = sorted({c.key for c in edge.guard.conditions} - answers.keys())
    for values in assignments(open_keys):
        known = {**answers, **values}
        if not edge.guard.holds(lambda condition, known=known: known[condition.key]):
            return False
    return True


def graph_for(flat: FlatTree, loops: str) -> ActionGraph:
    # The walk only needs to know that the tree came from py_trees.
    return build_graph(replace(flat, format="py_trees") if loops == NEXT_TICK else flat)
