"""The ``beehave`` command line.

Examples::

    beehave graph mission.xml                 # transitions as text
    beehave graph mission.xml -f mermaid -o mission.mmd
    beehave graph mission.xml --view phases   # collapsed into the ontology's phases
    beehave graph mission.xml -f html -o mission.html   # a page that draws the phases
    beehave graph mission.xml --raw-guards    # one edge per way through the tree
    beehave stats mission.xml                 # size, reduction, breakage
    beehave trees mission.xml                 # list the trees in the files
    beehave ids mission.xml                   # runtime ids and paths of every node
    beehave diff old/mission.xml mission.xml  # what changed in the action graph
    beehave lint mission.xml                  # gaps: unhandled failures, dead branches...
    beehave replay mission.xml --trace run.jsonl   # a recorded run, as actions
    beehave schema                            # the JSON Schema of `graph -f json`
    beehave mcp --root .                      # an MCP server for a coding assistant
    beehave graph --py-trees robot.trees:create_root   # a py_trees tree (runs that code)
    beehave graph behavior_trees/ -t NavigateToPose     # every tree in a folder
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from beehave import __version__
from beehave._escape import visible
from beehave.api import analyze, analyze_py_trees
from beehave.config import Config, find_config, load_config
from beehave.diagnostics import Severity
from beehave.diff import diff_graphs
from beehave.errors import BeehaveError
from beehave.gaps import find_gaps
from beehave.hashing import graph_hash, tree_hash
from beehave.ids import IdScheme, runtime_ids, runtime_ids_document
from beehave.live import DEFAULT_SYNC_PERIOD, TraceError, load_trace, parse_trace, replay
from beehave.parsers import parse_file
from beehave.parsers.pytrees import from_py_trees, load_py_trees
from beehave.phases import phase_view, require_phase_view
from beehave.render import FORMATS, Labels, View, to_html
from beehave.render.html import normalise_origin
from beehave.schema import SCHEMA_VERSIONS, SCHEMAS, schema_text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from beehave.api import Analysis
    from beehave.diagnostics import Diagnostic
    from beehave.model import Document
    from beehave.phases import PhaseView


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code.

    Exit codes: 0 on success, 1 when the input cannot be analysed, 2 on a usage error,
    3 when ``beehave diff --exit-code`` finds a change, ``beehave lint --exit-code`` a
    finding, or ``beehave replay --exit-code`` a step the graph does not explain.
    """
    args = _parser().parse_args(argv)
    args.check(args)
    try:
        return int(args.run(args))
    except BeehaveError as exc:
        message = str(exc)
    except RecursionError:
        message = "the input is nested too deeply to analyse"
    except OSError as exc:
        # Reading is reported where it happens; what is left is writing the output.
        where = f" {exc.filename}" if exc.filename else ""
        message = f"cannot write{where}: {exc.strerror or exc}"
    print(f"beehave: error: {visible(message)}", file=sys.stderr)
    return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="beehave",
        description="Show only the actions a behavior tree can take, and what runs next.",
    )
    parser.add_argument("--version", action="version", version=f"beehave {__version__}")
    commands = parser.add_subparsers(title="commands", required=True, metavar="COMMAND")

    graph = commands.add_parser("graph", help="build the action graph of a tree")
    _common(graph)
    _raw_guards(graph)
    graph.set_defaults(parser=graph)
    graph.add_argument(
        "-f",
        "--format",
        choices=sorted(FORMATS),
        default="text",
        help="output format (default: text). html is one self-contained page that draws "
        "the phase view and takes live status events",
    )
    graph.add_argument("-o", "--output", type=Path, help="write to a file instead of stdout")
    graph.add_argument(
        "--labels",
        choices=[labels.value for labels in Labels],
        help="node: the names the tree uses (default); operator: the labels of the "
        "ontology in the config, where it has one (default for html). JSON always has both",
    )
    graph.add_argument(
        "--view",
        choices=[view.value for view in View],
        default=View.ACTIONS.value,
        help="actions: one box per action (default); phases: one box per phase visit, "
        "from the phases the ontology gives the actions. JSON always has both, and html "
        "always draws the phases",
    )
    graph.add_argument(
        "--allowed-origin",
        type=_origin,
        metavar="ORIGIN",
        help="html: the origin of the page that embeds this one in an <iframe>, such as "
        "https://gcs.example. The page then takes status events from that page only. "
        "Without it, any window that holds a reference to the page can send events",
    )
    graph.add_argument(
        "--print-hash",
        action="store_true",
        help="print the graph hash and the tree hash instead of the graph",
    )
    graph.set_defaults(run=_graph)

    stats = commands.add_parser("stats", help="print size, reduction and breakage metrics")
    _common(stats)
    _raw_guards(stats)
    stats.set_defaults(parser=stats)
    stats.add_argument("--json", action="store_true", help="print the metrics as JSON")
    stats.set_defaults(run=_stats)

    ids = commands.add_parser(
        "ids", help="list every node with its runtime id, path and action vertex"
    )
    _common(ids)
    ids.set_defaults(parser=ids)
    ids.add_argument(
        "--scheme",
        choices=[scheme.value for scheme in IdScheme],
        default=IdScheme.BTCPP_V4.value,
        help="btcpp-v4: from 1, like BT.CPP v4 UIDs (default); preorder: from 0",
    )
    ids.add_argument("--json", action="store_true", help="print the nodes as JSON")
    ids.set_defaults(run=_ids)

    diff = commands.add_parser("diff", help="compare the action graphs of two trees")
    diff.add_argument("old", type=Path, help="the old tree: a file or a folder")
    diff.add_argument("new", type=Path, help="the new tree: a file or a folder")
    diff.add_argument("-t", "--tree", help="tree to compare in both (default: the main tree)")
    diff.add_argument(
        "-f",
        "--format",
        choices=["text", "markdown", "json"],
        default="text",
        help="output format (default: text)",
    )
    diff.add_argument("-o", "--output", type=Path, help="write to a file instead of stdout")
    diff.add_argument("--exit-code", action="store_true", help="exit with 3 when the graphs differ")
    diff.add_argument("-c", "--config", type=Path, help="project config (default: ./beehave.yaml)")
    diff.add_argument(
        "--package",
        action="append",
        default=[],
        metavar="NAME=DIR",
        help='where <include ros_pkg="NAME"> finds the package; repeat for several',
    )
    diff.add_argument("-q", "--quiet", action="store_true", help="do not print warnings")
    _raw_guards(diff)
    diff.set_defaults(run=_diff, parser=diff, check=_check_packages)

    _replay_parser(commands)
    _lint_parser(commands)

    trees = commands.add_parser("trees", help="list the trees defined in the files")
    _inputs(trees)
    trees.set_defaults(run=_trees, parser=trees, check=_check_inputs)

    schema = commands.add_parser(
        "schema", help="print the JSON Schema of the document `graph -f json` writes"
    )
    schema.add_argument(
        "name",
        nargs="?",
        choices=sorted(SCHEMAS),
        default="action-graph",
        help="the document (default: action-graph)",
    )
    schema.add_argument(
        "--document-version",
        type=int,
        choices=sorted({number for versions in SCHEMA_VERSIONS.values() for number in versions}),
        help="the `version` of the documents to describe (default: the one this Beehave writes)",
    )
    schema.add_argument("-o", "--output", type=Path, help="write to a file instead of stdout")
    schema.set_defaults(run=_schema, parser=schema, check=lambda args: None)

    _mcp_parser(commands)
    return parser


def _mcp_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    mcp = commands.add_parser("mcp", help="serve the tools above over MCP, for a coding assistant")
    mcp.add_argument(
        "--root",
        type=Path,
        default=Path(),
        help="the only folder the tools may read (default: the current folder)",
    )
    mcp.set_defaults(run=_mcp, parser=mcp, check=lambda args: None)


def _replay_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    run = commands.add_parser(
        "replay", help="follow a recorded run on the action graph: timeline, events, frames"
    )
    _common(run)
    run.set_defaults(parser=run)
    run.add_argument(
        "--trace",
        type=Path,
        required=True,
        metavar="FILE",
        help="the recorded run, as trace lines (JSON Lines); - reads standard input",
    )
    run.add_argument(
        "-f",
        "--format",
        choices=["text", "events", "frames", "binary"],
        default="text",
        help="text: the timeline and what can run next (default); events: decoded status "
        "events, one JSON object per line; frames: the wire frames in hexadecimal with "
        "the byte total; binary: the same frames as raw bytes",
    )
    run.add_argument("-o", "--output", type=Path, help="write to a file instead of stdout")
    run.add_argument(
        "--labels",
        choices=[labels.value for labels in Labels],
        default=Labels.NODE.value,
        help="node: the names the tree uses (default); operator: the labels of the ontology",
    )
    run.add_argument(
        "--no-next", action="store_true", help="text: do not list what can run after each action"
    )
    run.add_argument(
        "--sync-period",
        type=_seconds,
        default=DEFAULT_SYNC_PERIOD,
        metavar="SECONDS",
        help="frames: send HELLO and STATE again this often, in trace time "
        f"(default: {DEFAULT_SYNC_PERIOD:g}; 0: only at the start)",
    )
    run.add_argument(
        "--timestamps", action="store_true", help="frames: put the time of each change in its frame"
    )
    run.add_argument(
        "--exit-code",
        action="store_true",
        help="exit with 3 when a step is neither an edge of the graph nor a known approximation",
    )
    _raw_guards(run)
    run.set_defaults(run=_replay)


def _origin(value: str) -> str:
    try:
        return normalise_origin(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError("must be a finite number of seconds, 0 or more")
    return seconds


def _lint_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    lint = commands.add_parser(
        "lint", help="report gaps: unhandled failures, dead branches, fall-throughs"
    )
    _common(lint)
    _raw_guards(lint)
    lint.set_defaults(parser=lint)
    lint.add_argument(
        "-f",
        "--format",
        choices=["text", "markdown", "json"],
        default="text",
        help="output format (default: text)",
    )
    lint.add_argument("-o", "--output", type=Path, help="write to a file instead of stdout")
    lint.add_argument(
        "--labels",
        choices=[labels.value for labels in Labels],
        default=Labels.NODE.value,
        help="node: the witness edges with the names the tree uses (default); operator: "
        "with the labels of the ontology. A finding always names its node and its path. "
        "JSON always has both",
    )
    lint.add_argument(
        "--exit-code",
        action="store_true",
        help="exit with 3 when a finding is at least as severe as --fail-on",
    )
    lint.add_argument(
        "--fail-on",
        choices=[severity.value for severity in Severity],
        default=Severity.WARNING.value,
        help="the lowest severity --exit-code fails on (default: warning)",
    )
    lint.set_defaults(run=_lint)


def _inputs(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "files",
        nargs="*",
        type=Path,
        metavar="FILE",
        help="BT.CPP XML files, or folders: every .xml file directly in a folder is read",
    )
    parser.add_argument(
        "--py-trees",
        metavar="SPEC",
        help="read a py_trees tree instead: module:function or file.py:function. "
        "This imports the module and calls the function, so it runs that code",
    )
    parser.add_argument(
        "--kwargs", metavar="JSON", help="arguments for the --py-trees function, as a JSON object"
    )
    parser.add_argument(
        "-c", "--config", type=Path, help="project config (default: ./beehave.yaml)"
    )
    parser.add_argument(
        "--package",
        action="append",
        default=[],
        metavar="NAME=DIR",
        help='where <include ros_pkg="NAME"> finds the package; repeat for several',
    )


def _common(parser: argparse.ArgumentParser) -> None:
    _inputs(parser)
    parser.set_defaults(check=_check_inputs)
    parser.add_argument("-t", "--tree", help="tree to analyse (default: the main tree)")
    parser.add_argument("-q", "--quiet", action="store_true", help="do not print warnings")


def _raw_guards(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--raw-guards",
        action="store_true",
        help="do not merge edges or simplify guards: one edge per way through the tree",
    )


def _check_packages(args: argparse.Namespace) -> None:
    for value in args.package:
        name, _, directory = value.partition("=")
        if not name or not directory:
            args.parser.error(
                "--package takes NAME=DIR, for example --package my_robot_bt=src/my_robot_bt"
            )


def _check_inputs(args: argparse.Namespace) -> None:
    error = args.parser.error
    _check_packages(args)
    if args.files and args.py_trees:
        error("give tree files or --py-trees, not both")
    if not args.files and not args.py_trees:
        error("give tree files or --py-trees")
    if args.py_trees and getattr(args, "tree", None):
        error("--tree does not apply to --py-trees")
    if args.kwargs is None:
        return
    if not args.py_trees:
        error("--kwargs needs --py-trees")
    try:
        kwargs = json.loads(args.kwargs)
    except json.JSONDecodeError:
        kwargs = None
    if not isinstance(kwargs, dict):
        error("--kwargs must be a JSON object")
    args.kwargs = kwargs


def _config(args: argparse.Namespace) -> Config:
    path = args.config or find_config()
    config = load_config(path) if path else Config()
    if not args.package:
        return config
    packages = dict(config.packages)
    for value in args.package:
        name, _, directory = value.partition("=")
        packages[name] = Path(directory)
    return replace(config, packages=packages)


def _analysis(args: argparse.Namespace, config: Config | None = None) -> Analysis:
    config = config or _config(args)
    simplify = not getattr(args, "raw_guards", False)
    if args.py_trees:
        tree = load_py_trees(args.py_trees, **(args.kwargs or {}))
        return analyze_py_trees(tree, config=config, simplify=simplify)
    return analyze(*args.files, tree=args.tree, config=config, simplify=simplify)


def _document(args: argparse.Namespace) -> Document:
    if args.py_trees:
        tree = load_py_trees(args.py_trees, **(args.kwargs or {}))
        return from_py_trees(tree, config=_config(args))
    return parse_file(*args.files, config=_config(args))


def _graph(args: argparse.Namespace) -> int:
    if args.allowed_origin and (args.format != "html" or args.print_hash):
        args.parser.error("--allowed-origin only applies to -f html")
    result = _analysis(args)
    _warn(result.graph.diagnostics, quiet=args.quiet)
    if args.print_hash:
        output = f"graph {graph_hash(result.graph)}\ntree  {tree_hash(result.tree)}\n"
    else:
        html = args.format == "html"
        if args.format == "json":
            # JSON has both views whatever --view says, and `null` for the phase
            # view when there is none: nothing to require.
            if args.view == View.PHASES.value:
                _warn(phase_view(result.graph).diagnostics, quiet=args.quiet)
        elif html or args.view == View.PHASES.value:
            _warn(_phases(args, result).diagnostics, quiet=args.quiet)
        labels = args.labels or (Labels.OPERATOR if html else Labels.NODE).value
        if html:
            output = to_html(result.graph, labels=labels, allowed_origin=args.allowed_origin)
        else:
            output = FORMATS[args.format](result.graph, labels=labels, view=args.view)
    _write(output, args.output)
    return 0


def _phases(args: argparse.Namespace, result: Analysis) -> PhaseView:
    if result.ontology is None:
        path = args.config or find_config()
        found = f"{path} has no `ontology:` section" if path else "no beehave.yaml was found"
        msg = (
            f"the phase view needs an ontology, and {found}. Add `ontology: actions:` to "
            "beehave.yaml and give each action a `phase`"
        )
        raise BeehaveError(msg)
    return require_phase_view(result.graph)


def _stats(args: argparse.Namespace) -> int:
    result = _analysis(args)
    _warn(result.graph.diagnostics, quiet=args.quiet)
    if args.json:
        sys.stdout.write(json.dumps(result.stats.to_dict(), indent=2) + "\n")
    else:
        sys.stdout.write(result.stats.to_text())
    return 0


def _ids(args: argparse.Namespace) -> int:
    result = _analysis(args)
    _warn(result.graph.diagnostics, quiet=args.quiet)
    scheme = IdScheme(args.scheme)
    nodes = runtime_ids(result.tree, scheme)
    # An action or a parallel region; the two ends of a region's branches have no node.
    vertices = {v.node.path: v.id for v in result.graph.vertices if v.node}
    if args.json:
        data = runtime_ids_document(result.tree, scheme, vertices=vertices)
        sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        return 0
    rows = [("ID", "KIND", "VERTEX", "RUNTIME PATH", "PATH")]
    rows += [
        (
            str(node.id),
            node.kind.value,
            vertices.get(node.ref.path, "-"),
            node.ref.runtime_path or "-",
            node.ref.path,
        )
        for node in nodes.values()
    ]
    shown = [[visible(cell) for cell in row] for row in rows]
    widths = [max(len(row[i]) for row in shown) for i in range(4)]
    for row in shown:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=False)]
        sys.stdout.write("  ".join([*cells, row[4]]) + "\n")
    return 0


def _diff(args: argparse.Namespace) -> int:
    config = _config(args)
    simplify = not args.raw_guards
    old = analyze(args.old, tree=args.tree, config=config, simplify=simplify)
    new = analyze(args.new, tree=args.tree, config=config, simplify=simplify)
    _warn(old.graph.diagnostics + new.graph.diagnostics, quiet=args.quiet)
    result = diff_graphs(old.graph, new.graph)
    renderers = {"text": result.to_text, "markdown": result.to_markdown, "json": result.to_json}
    _write(renderers[args.format](), args.output)
    return 3 if args.exit_code and result.changed else 0


def _replay(args: argparse.Namespace) -> int:
    result = _analysis(args)
    if str(args.trace) == "-":
        try:
            text = sys.stdin.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise TraceError(f"cannot read the trace from standard input: {exc}") from exc
        trace = parse_trace(text, name="<stdin>")
    else:
        trace = load_trace(args.trace)
    run = replay(result.graph, result.tree, trace)
    _warn(result.graph.diagnostics, quiet=args.quiet)
    if not args.quiet:
        notes = []
        if run.different_tree:
            notes.append("the trace was recorded on another tree: its hash is not this tree's")
        if run.unknown:
            ids = ", ".join(str(node) for node in run.unknown)
            more = f" (and others, in {run.unknown_more} more lines)" if run.unknown_more else ""
            notes.append(f"the trace names nodes this tree does not have: {ids}{more}")
        if run.ambiguous:
            names = ", ".join(run.ambiguous)
            notes.append(f"several nodes share a name, so its transitions were not used: {names}")
        for note in notes:
            print(f"beehave: warning: {visible(note)}", file=sys.stderr)
    options = {"sync_period": args.sync_period, "timestamps": args.timestamps}
    if args.format == "binary":
        data = b"".join(frame.data for frame in run.frames(**options))
        if args.output:
            args.output.write_bytes(data)
        else:
            sys.stdout.buffer.write(data)
        return 3 if args.exit_code and run.unexplained else 0
    if args.format == "events":
        output = run.to_jsonl()
    elif args.format == "frames":
        output = run.to_frames_text(args.labels, **options)
    else:
        output = run.to_text(args.labels, hints=not args.no_next)
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return 3 if args.exit_code and run.unexplained else 0


def _lint(args: argparse.Namespace) -> int:
    config = _config(args)
    result = _analysis(args, config)
    _warn(result.graph.diagnostics, quiet=args.quiet)
    report = find_gaps(result.graph, result.tree, config=config)
    if args.format == "json":
        output = report.to_json()
    else:
        render = report.to_markdown if args.format == "markdown" else report.to_text
        output = render(args.labels)
    _write(output, args.output)
    return 3 if args.exit_code and report.count(Severity(args.fail_on)) else 0


def _trees(args: argparse.Namespace) -> int:
    document = _document(args)
    for tree_id in document.trees:
        suffix = " (main)" if tree_id == document.main_tree else ""
        sys.stdout.write(f"{visible(tree_id)}{suffix}\n")
    return 0


def _schema(args: argparse.Namespace) -> int:
    _write(schema_text(args.name, args.document_version), args.output)
    return 0


def _mcp(args: argparse.Namespace) -> int:
    try:
        from beehave.mcp import serve  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - the extra is not installed
        msg = "the MCP server needs the mcp package: pip install 'beehave-bt[mcp]'"
        raise BeehaveError(msg) from exc
    return serve(args.root)


def _write(output: str, path: Path | None) -> None:
    if path:
        path.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)


def _warn(diagnostics: Sequence[Diagnostic], *, quiet: bool) -> None:
    if quiet:
        return
    for diagnostic in diagnostics:
        print(f"beehave: {visible(str(diagnostic))}", file=sys.stderr)
