"""Trace lines: a recorded run, one node transition per line.

A trace is a JSON Lines file. The first line is a header; every other line is
one status change of one node::

    {"beehave-trace": 1, "scheme": "btcpp-v4", "tree": "DroneMission"}
    {"t": 0.0, "node": 6, "status": "RUNNING"}
    {"t": 2.0, "node": 6, "status": "SUCCESS"}

The header says how lines name their node (:class:`~beehave.live.Scheme`) and,
optionally, which tree ran: ``tree``, ``graph_hash`` and ``tree_hash``. A line
has ``node`` (an integer for ``btcpp-v4`` and ``preorder``, text otherwise),
``status`` (``IDLE``, ``RUNNING``, ``SUCCESS``, ``FAILURE`` or ``SKIPPED``, in
any case), and optionally ``t`` (seconds, on any clock) and its own ``scheme``.
Keys a reader does not know are ignored, so a writer may add its own (a
``name`` for people, say). Blank lines are skipped.

The format is what any logger can write and any transport can carry; Beehave
reads it and never writes one during a mission.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from beehave.errors import BeehaveError
from beehave.live.tracker import Scheme, Status

TRACE_VERSION = 1
"""The version of the trace line format, in the header's ``beehave-trace``."""
_INTEGER_SCHEMES = (Scheme.BTCPP_V4, Scheme.PREORDER)


class TraceError(BeehaveError):
    """A trace file is not in the trace line format."""


@dataclass(frozen=True)
class Transition:
    """One line of a trace: a node changed status.

    Attributes:
        node: The node's id in the trace's scheme (or in ``scheme``).
        status: The node's new status.
        t: When, in seconds, if the line says.
        scheme: How ``node`` names the node, when the line overrides the header.
    """

    node: int | str
    status: Status
    t: float | None = None
    scheme: Scheme | None = None


@dataclass(frozen=True)
class Trace:
    """A recorded run.

    Attributes:
        transitions: The node transitions, in the order they happened.
        scheme: How lines name their node.
        tree: The ID of the tree that ran, if the header says.
        graph_hash: The graph hash of that tree, if the header says.
        tree_hash: The tree hash of that tree, if the header says.
    """

    transitions: tuple[Transition, ...] = ()
    scheme: Scheme = Scheme.BTCPP_V4
    tree: str | None = None
    graph_hash: str | None = None
    tree_hash: str | None = None

    def to_jsonl(self) -> str:
        """Write the trace in the trace line format."""
        header: dict[str, Any] = {"beehave-trace": TRACE_VERSION, "scheme": self.scheme.value}
        for key in ("tree", "graph_hash", "tree_hash"):
            if getattr(self, key) is not None:
                header[key] = getattr(self, key)
        lines = [header]
        for transition in self.transitions:
            line: dict[str, Any] = {}
            if transition.t is not None:
                line["t"] = transition.t
            line["node"] = transition.node
            if transition.scheme is not None:
                line["scheme"] = transition.scheme.value
            line["status"] = transition.status.name
            lines.append(line)
        return "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)


def load_trace(path: str | Path) -> Trace:
    """Read a trace file.

    Raises:
        TraceError: If the file is missing or is not a trace.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise TraceError(f"cannot read the trace {path}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise TraceError(f"cannot read the trace {path}: it is not UTF-8 ({exc.reason})") from exc
    return parse_trace(text, name=str(path))


def parse_trace(text: str, *, name: str = "trace") -> Trace:
    """Read a trace from its text.

    Args:
        text: The JSON lines.
        name: What to call the trace in error messages.

    Raises:
        TraceError: If a line is not valid, with its line number.
    """
    header: dict[str, Any] | None = None
    scheme = Scheme.BTCPP_V4
    transitions: list[Transition] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        where = f"{name}:{number}"
        try:
            line = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TraceError(f"{where}: not JSON ({exc.msg})") from exc
        except RecursionError:
            raise TraceError(f"{where}: not a trace line (nested too deeply)") from None
        except ValueError as exc:  # a number with thousands of digits
            reason = "a number in it is too long to read"
            raise TraceError(f"{where}: not a trace line ({reason})") from exc
        if not isinstance(line, dict):
            raise TraceError(f"{where}: a trace line is a JSON object")
        if header is None:
            header = _header(line, where)
            scheme = _scheme(header.get("scheme", scheme.value), where)
            continue
        transitions.append(_transition(line, scheme, where))
    if header is None:
        raise TraceError(f"{name}: the trace is empty; its first line is the header")
    return Trace(
        tuple(transitions),
        scheme,
        *(_text(header, key, f"{name}:1") for key in ("tree", "graph_hash", "tree_hash")),
    )


def _header(line: dict[str, Any], where: str) -> dict[str, Any]:
    version = line.get("beehave-trace")
    if version is None:
        raise TraceError(f'{where}: the first line is the header: {{"beehave-trace": 1, ...}}')
    if version != TRACE_VERSION or isinstance(version, bool):
        raise TraceError(
            f"{where}: trace format version {version!r}; this Beehave reads version {TRACE_VERSION}"
        )
    return line


def _text(header: dict[str, Any], key: str, where: str) -> str | None:
    value = header.get(key)
    if value is not None and not isinstance(value, str):
        raise TraceError(f"{where}: {key} must be text")
    return value


def _scheme(value: object, where: str) -> Scheme:
    try:
        return Scheme(value)
    except ValueError:
        known = ", ".join(scheme.value for scheme in Scheme)
        raise TraceError(f"{where}: unknown scheme {value!r}; use one of {known}") from None


def _transition(line: dict[str, Any], default: Scheme, where: str) -> Transition:
    scheme = _scheme(line["scheme"], where) if "scheme" in line else None
    node = line.get("node")
    integer = (scheme or default) in _INTEGER_SCHEMES
    if isinstance(node, bool) or not isinstance(node, int if integer else str):
        kind = "an integer" if integer else "text"
        raise TraceError(f"{where}: node must be {kind} in the {(scheme or default).value} scheme")
    try:
        status = Status.parse(line["status"])
    except (KeyError, ValueError, AttributeError):
        names = ", ".join(status.name for status in Status)
        raise TraceError(f"{where}: status must be one of {names}") from None
    t = line.get("t")
    if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float))):
        raise TraceError(f"{where}: t must be a number of seconds")
    if t is not None and not math.isfinite(t):
        raise TraceError(f"{where}: t must be a finite number of seconds")
    return Transition(node, status, None if t is None else float(t), scheme)


__all__ = ["TRACE_VERSION", "Trace", "TraceError", "Transition", "load_trace", "parse_trace"]
