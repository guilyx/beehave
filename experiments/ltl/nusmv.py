"""Run NuSMV on an exported model and read its answer back.

NuSMV is never imported or bundled: it is an optional program found on
``PATH`` (or named by the ``BEEHAVE_NUSMV`` environment variable) and called as
a subprocess on a text file.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from experiments.ltl.model import HOLDS, NOT_APPLICABLE, VIOLATED, Step, Verdict, Witness
from experiments.ltl.smv import OUTCOMES, TOTAL

if TYPE_CHECKING:
    from beehave.graph import ActionGraph, Condition
    from experiments.ltl.rules import Rule
    from experiments.ltl.smv import SmvModel

ENV = "BEEHAVE_NUSMV"
TIMEOUT = 60.0

_VERDICT = re.compile(r"^-- (?:specification|invariant) .* is (true|false)\s*$", re.MULTILINE)
_STATE = re.compile(r"^\s*-> State: \S+ <-\s*$")
_ASSIGN = re.compile(r"^\s*(\w+) = (\w+)\s*$")
_REACHABLE = re.compile(r"reachable states: (\S+) \(2\^(\S+)\) out of (\S+)")
_OUTCOMES = {name: outcome for outcome, name in OUTCOMES.items()}


class NuSmvError(RuntimeError):
    """NuSMV could not be run, or its output could not be read."""


def find_nusmv() -> str | None:
    """Return the NuSMV program to call, if one is installed."""
    return os.environ.get(ENV) or shutil.which("NuSMV") or shutil.which("nusmv")


def parse_output(text: str, conditions: dict[str, Condition]) -> tuple[bool, Witness | None]:
    """Read NuSMV's answer for one specification.

    Args:
        text: What NuSMV printed.
        conditions: For each SMV variable, the check it stands for.

    Returns:
        Whether the specification holds and, if not, the counterexample.

    Raises:
        NuSmvError: If the text holds no verdict.
    """
    verdict = _VERDICT.search(text)
    if verdict is None:
        msg = f"no verdict in NuSMV's output:\n{text.strip()}"
        raise NuSmvError(msg)
    if verdict.group(1) == "true":
        return True, None
    current: dict[str, str] = {}
    steps: list[Step] = []
    loop: int | None = None
    pending = False

    def flush() -> None:
        values = {atom: current.get(var) == "TRUE" for var, atom in conditions.items()}
        steps.append(Step(current["state"], _OUTCOMES.get(current.get("outcome", "")), values))

    for line in text[verdict.end() :].splitlines():
        if "Loop starts here" in line:
            if pending:
                flush()
                pending = False
            loop = len(steps)
        elif _STATE.match(line):
            if pending:
                flush()
            pending = True
        elif pending and (assign := _ASSIGN.match(line)):
            current[assign.group(1)] = assign.group(2)
    if pending:
        flush()
    return False, Witness(tuple(steps), loop)


def _call(program: str, text: str, *options: str) -> str:
    with tempfile.TemporaryDirectory(prefix="beehave-ltl-") as folder:
        path = Path(folder) / "model.smv"
        path.write_text(text, encoding="utf-8")
        try:
            done = subprocess.run(  # noqa: S603 - the program is the user's own NuSMV
                [program, *options, str(path)],
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            msg = f"could not run {program}: {error}"
            raise NuSmvError(msg) from error
    if done.returncode != 0:
        msg = f"{program} failed:\n{done.stderr.strip() or done.stdout.strip()}"
        raise NuSmvError(msg)
    return done.stdout


def reachable_states(model: SmvModel, program: str) -> tuple[int, int]:
    """Return how many states NuSMV reaches, and how many the model has.

    Raises:
        NuSmvError: If NuSMV cannot be run or prints no count.
    """
    found = _REACHABLE.search(_call(program, model.body, "-r"))
    if found is None:
        msg = "NuSMV printed no state count"
        raise NuSmvError(msg)
    return int(float(found.group(1))), int(float(found.group(3)))


def run_nusmv(
    graph: ActionGraph, model: SmvModel, rule: Rule, program: str | None = None
) -> Verdict:
    """Check one rule with NuSMV.

    Raises:
        NuSmvError: If NuSMV is not installed, fails, or prints no verdict.
    """
    program = program or find_nusmv()
    if program is None:
        msg = f"NuSMV not found: put it on PATH or set {ENV}"
        raise NuSmvError(msg)
    if not rule.applies(graph):
        return Verdict(rule, NOT_APPLICABLE, "nusmv", detail="the tree has no such action")
    started = time.perf_counter()
    holds, witness = parse_output(_call(program, model.text(rule.id)), model.conditions)
    seconds = time.perf_counter() - started
    return Verdict(rule, HOLDS if holds else VIOLATED, "nusmv", witness, seconds)


def guards_total(model: SmvModel, program: str) -> tuple[bool, Witness | None]:
    """Check that an edge can always be taken: the guards of the graph leave no gap."""
    return parse_output(_call(program, model.text(TOTAL)), model.conditions)
