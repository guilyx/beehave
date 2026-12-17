"""Trace lines, replay and ``beehave replay`` (RT1, RT4, RT6 in part)."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

import pytest

import beehave
from beehave.cli import main
from beehave.live import (
    Decoder,
    DeviationClass,
    Scheme,
    Status,
    Trace,
    TraceError,
    Transition,
    frame_summary,
    load_trace,
    parse_trace,
    replay,
)
from tests.conftest import EXAMPLES
from tests.tracing import (
    AERIAL,
    MOBILE,
    NAV2_MODELS,
    NAV2_TREE,
    example_traces,
    nav2_replanning_run,
    scripted,
)

if TYPE_CHECKING:
    from pathlib import Path

    from beehave.live import Replay

TRACES = AERIAL.parent / "traces"
HEADER = '{"beehave-trace": 1}\n'


def played(name: str, config: beehave.Config | None = None) -> Replay:
    result = beehave.analyze(AERIAL, config=config)
    return replay(result.graph, result.tree, load_trace(TRACES / f"{name}.jsonl"))


# ------------------------------------------------------------ trace lines ---


def test_a_trace_is_a_header_then_one_transition_per_line() -> None:
    text = (
        '{"beehave-trace": 1, "scheme": "preorder", "tree": "Main", "graph_hash": "sha256:ab"}\n'
        '{"t": 0, "node": 5, "status": "RUNNING"}\n'
        "\n"
        '{"node": "Arm", "scheme": "name", "status": "success", "name": "ignored"}\n'
    )

    trace = parse_trace(text)

    assert trace == Trace(
        (
            Transition(5, Status.RUNNING, 0.0),
            Transition("Arm", Status.SUCCESS, None, Scheme.NAME),
        ),
        Scheme.PREORDER,
        tree="Main",
        graph_hash="sha256:ab",
    )


def test_the_scheme_defaults_to_bt_cpp_v4_uids() -> None:
    assert parse_trace(HEADER).scheme is Scheme.BTCPP_V4


def test_a_trace_is_written_the_way_it_is_read() -> None:
    trace = Trace(
        (Transition(5, Status.RUNNING, 0.5), Transition("Arm", Status.IDLE, None, Scheme.NAME)),
        Scheme.PREORDER,
        tree="Main",
        tree_hash="sha256:cd",
    )

    text = trace.to_jsonl()

    assert text == (
        '{"beehave-trace": 1, "scheme": "preorder", "tree": "Main", "tree_hash": "sha256:cd"}\n'
        '{"t": 0.5, "node": 5, "status": "RUNNING"}\n'
        '{"node": "Arm", "scheme": "name", "status": "IDLE"}\n'
    )
    assert parse_trace(text) == trace


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "trace: the trace is empty; its first line is the header"),
        ('{"node": 1, "status": "IDLE"}\n', "trace:1: the first line is the header"),
        ('{"beehave-trace": 2}\n', "trace:1: trace format version 2; this Beehave reads version 1"),
        ('{"beehave-trace": true}\n', "trace:1: trace format version True"),
        ('{"beehave-trace": 1, "scheme": "uid"}\n', "trace:1: unknown scheme 'uid'; use one of"),
        ('{"beehave-trace": 1, "tree": 3}\n', "trace:1: tree must be text"),
        (HEADER + "not json\n", r"trace:2: not JSON \(Expecting value\)"),
        (HEADER + "[1, 2]\n", "trace:2: a trace line is a JSON object"),
        (HEADER + '{"node": "Arm", "status": "IDLE"}\n', "trace:2: node must be an integer in"),
        (HEADER + '{"node": true, "status": "IDLE"}\n', "trace:2: node must be an integer"),
        (HEADER + '{"status": "IDLE"}\n', "trace:2: node must be an integer"),
        (
            HEADER + '{"node": 1, "scheme": "path", "status": "IDLE"}\n',
            "node must be text in the path",
        ),
        (HEADER + '{"node": 1, "scheme": "nope", "status": "IDLE"}\n', "unknown scheme 'nope'"),
        (HEADER + '{"node": 1, "status": "HALTED"}\n', "trace:2: status must be one of IDLE, RUN"),
        (HEADER + '{"node": 1, "status": 3}\n', "trace:2: status must be one of"),
        (HEADER + '{"node": 1}\n', "trace:2: status must be one of"),
        (HEADER + '{"node": 1, "status": "IDLE", "t": "now"}\n', "trace:2: t must be a number"),
        (HEADER + '{"node": 1, "status": "IDLE", "t": false}\n', "trace:2: t must be a number"),
    ],
)
def test_a_line_that_is_not_a_trace_line_is_refused_with_its_number(
    text: str, message: str
) -> None:
    with pytest.raises(TraceError, match=message):
        parse_trace(text)


def test_a_trace_file_that_cannot_be_read_is_a_trace_error(tmp_path: Path) -> None:
    with pytest.raises(TraceError, match="cannot read the trace"):
        load_trace(tmp_path / "missing.jsonl")


# ------------------------------------------------------ the example traces ---


def test_the_example_traces_are_what_the_reference_interpreter_gives() -> None:
    """To refresh them after a change on purpose: ``python3 -m tests.tracing``."""
    for file, trace in example_traces().items():
        assert file.read_text(encoding="utf-8") == trace.to_jsonl(), file.name


def test_the_nominal_drone_run() -> None:
    run = played("nominal")

    assert run.timeline() == (
        "START -> Arm ok -> TakeOff ok -> FlyToWaypoint ok -> CaptureImage ok -> FlyHome ok "
        "-> Land ok -> Disarm ok -> SUCCESS\n"
    )
    assert not run.deviations
    assert not run.different_tree
    assert (run.ignored, run.unknown, run.ambiguous) == (24, (), ())


def test_a_failure_and_its_fallback() -> None:
    run = played("divert")

    assert run.timeline() == (
        "START -> Arm ok -> TakeOff ok -> FlyToWaypoint ok -> CaptureImage ok -> FlyHome FAILED "
        "-> FindLandingSpot ok -> FlyToLandingSpot ok -> Land ok -> Disarm ok -> SUCCESS\n"
    )
    assert not run.deviations


def test_a_retry_follows_the_edge_back() -> None:
    run = played("retry")

    assert run.timeline() == (
        "START -> Arm ok -> TakeOff ok -> FlyToWaypoint FAILED -> FlyToWaypoint ok "
        "-> CaptureImage ok -> FlyHome ok -> Land ok -> Disarm ok -> SUCCESS\n"
    )
    assert not run.deviations
    assert not run.approximate
    assert (
        "    50.0s  FlyToWaypoint FAILED\n"
        "    50.0s  FlyToWaypoint running\n"
        "             on success -> CaptureImage\n"
        "             on failure -> FlyToWaypoint if fewer than 3 attempts failed\n"
        "             on failure -> FlyHome if 3 attempts failed\n"
        "             if halted because IsBatteryCritical -> LandNow\n"
    ) in run.to_text()


def test_a_failsafe_follows_the_halted_edge() -> None:
    """The battery turns critical in flight: `examples/aerial/traces/failsafe.jsonl`."""
    config = beehave.load_config(EXAMPLES / "beehave.yaml")
    run = played("failsafe", config)

    assert run.timeline() == (
        "START -> Arm ok -> TakeOff ok -> FlyToWaypoint halted -> LandNow ok -> SUCCESS\n"
    )
    assert not run.deviations
    assert not run.different_tree
    text = run.to_text("operator")
    assert text.startswith(
        "START -> Arming the motors ok -> Taking off ok -> Flying to survey_point halted "
        "-> Emergency landing ok -> SUCCESS\n"
    )
    # LandNow starts on the halted edge of the flight, on the check the run showed.
    assert (
        "    31.0s  Emergency landing running\n"
        "             seen: battery critical\n"
        "             on success -> SUCCESS\n"
        "             on failure -> Arming the motors\n"
        "             if interrupted because battery not critical -> Arming the motors\n"
        "    31.0s  Flying to survey_point halted\n"
        "    43.0s  Emergency landing ok\n"
        "    43.0s  SUCCESS\n"
    ) in text
    paths = {v.id: v.node.path for v in run.graph.actions if v.node is not None}
    assert [json.loads(line) for line in run.to_jsonl().splitlines()][-4:] == [
        {"action": "a1", "status": "running", "seq": 5, "t": 31.0, "path": paths["a1"]},
        {"action": "a4", "status": "idle", "seq": 6, "t": 31.0, "path": paths["a4"]},
        {"action": "a1", "status": "success", "seq": 7, "t": 43.0, "path": paths["a1"]},
        {"terminal": "SUCCESS", "seq": 8, "t": 43.0},
    ]
    # 9 events, 9 DELTA frames of 3 bytes: a halt costs what any change costs.
    assert frame_summary(run.frames(sync_period=0)) == (
        "11 frames, 43 bytes: 1 HELLO = 12, 1 STATE = 4, 9 DELTA = 27"
    )


def test_the_text_lists_each_change_with_what_can_follow() -> None:
    result = beehave.analyze(MOBILE)
    run = replay(result.graph, result.tree, load_trace(MOBILE.parent / "traces" / "recovery.jsonl"))

    assert run.to_text() == (
        "START -> ComputePathToPose ok -> FollowPath FAILED -> BackUp ok -> Replan ok "
        "-> FollowNewPath ok -> SUCCESS\n"
        "\n"
        "     0.0s  ComputePathToPose running\n"
        "             seen: not IsBatteryLow\n"
        "             on success -> FollowPath\n"
        "             on failure -> FAILURE\n"
        "     1.0s  ComputePathToPose ok\n"
        "     1.0s  FollowPath running\n"
        "             on success -> SUCCESS\n"
        "             on failure -> BackUp if IsStuck\n"
        "             on failure -> ClearCostmaps if not IsStuck\n"
        "    13.0s  FollowPath FAILED\n"
        "    13.0s  BackUp running\n"
        "             seen: IsStuck\n"
        "             on success -> Replan\n"
        "             on failure -> ClearCostmaps\n"
        "    17.0s  BackUp ok\n"
        "    17.0s  Replan running\n"
        "             on success -> FollowNewPath\n"
        "             on failure -> FAILURE\n"
        "    18.0s  Replan ok\n"
        "    18.0s  FollowNewPath running\n"
        "             on success -> SUCCESS\n"
        "             on failure -> FAILURE\n"
        "    43.0s  FollowNewPath ok\n"
        "    43.0s  SUCCESS\n"
    )


def test_the_text_says_where_the_graph_is_approximate_and_what_deviated(tmp_path: Path) -> None:
    # A Timeout can halt its child: the walk says it does not draw that.
    tree = tmp_path / "tree.xml"
    tree.write_text(
        '<root><BehaviorTree ID="T"><Sequence><Arm/>'
        '<Timeout msec="500"><Fly/></Timeout><Land/></Sequence></BehaviorTree></root>',
        encoding="utf-8",
    )
    result = beehave.analyze(tree)  # uid: 2 Arm, 4 Fly, 5 Land
    lines = [(2, "SUCCESS"), (4, "RUNNING"), (4, "IDLE"), (5, "RUNNING")]
    trace = scripted(
        [(float(i), node, status) for i, (node, status) in enumerate(lines)], Scheme.BTCPP_V4
    )

    text = replay(result.graph, result.tree, trace).to_text()

    assert (
        "     3.0s  Land running\n"
        "             ! not an edge (known approximation): Land follows Fly, which was halted\n"
    ) in text
    assert text.endswith(
        "\n1 step is not an edge of the graph: 1 known approximation\n"
        "\nThe graph is approximate around 1 of 3 actions (see the warnings): other steps "
        "than the ones listed can follow them.\n"
    )


def test_the_text_without_hints_and_with_operator_labels() -> None:
    config = beehave.load_config(EXAMPLES / "beehave.yaml")
    run = played("divert", config)

    text = run.to_text("operator", hints=False)

    assert text.startswith("START -> Arming the motors ok -> Taking off ok -> ")
    assert "    93.0s  Flying home FAILED\n    93.0s  Looking for a landing spot running\n" in text
    assert "on success" not in text
    assert "approximate" not in text
    assert "on failure -> Looking for a landing spot" in run.to_text("operator")


STOP_AND_GO = """
<root><BehaviorTree ID="T">
  <ReactiveFallback>
    <Sequence><Stop/><Hold/></Sequence>
    <Parallel><Scan/><Fly/></Parallel>
  </ReactiveFallback>
</BehaviorTree></root>
"""


def test_halts_concurrency_restarts_and_unexplained_steps_read_on_one_line_each(
    tmp_path: Path,
) -> None:
    tree = tmp_path / "tree.xml"
    tree.write_text(STOP_AND_GO, encoding="utf-8")
    result = beehave.analyze(tree)  # uid: 3 Stop, 4 Hold, 6 Scan, 7 Fly
    lines = [(1, "RUNNING"), (3, "FAILURE"), (6, "RUNNING"), (7, "RUNNING"), (6, "IDLE")]
    lines += [(3, "RUNNING"), (3, "FAILURE"), (7, "SUCCESS"), (1, "SUCCESS"), (1, "IDLE")]
    lines += [(1, "RUNNING"), (3, "SUCCESS"), (1, "SKIPPED")]
    trace = scripted([(0.0, node, status) for node, status in lines], Scheme.BTCPP_V4)

    run = replay(result.graph, result.tree, Trace(tuple(t for t in trace.transitions)))

    assert run.timeline() == (
        "START -> Stop FAILED -> Scan halted ~> Fly ok ~> Stop FAILED -> SUCCESS\n"
        "START -> Stop ok !> SKIPPED\n"
    )
    note = "             ! not an edge"
    assert run.to_text(hints=False).splitlines()[3:] == [
        "     0.0s  Stop FAILED",
        "     0.0s  Scan running",
        "     0.0s  Fly running",
        f"{note} (known approximation): Fly started while Scan was still running",
        "     0.0s  Scan halted",
        "     0.0s  Stop running",
        f"{note} (known approximation): Stop started while Fly was still running",
        "     0.0s  Stop FAILED",
        "     0.0s  Fly ok",
        "     0.0s  SUCCESS",
        "     0.0s  new run",
        "     0.0s  Stop ok",
        "     0.0s  SKIPPED",
        f"{note} (unexplained): Stop success -> SKIPPED is not an edge of the graph",
        "",
        "3 steps are not edges of the graph: 2 known approximation, 1 unexplained",
    ]
    assert run.to_frames_text().splitlines()[-5:-2] == [
        "     0.0s  DELTA  b1 08 00                             new run",
        "     0.0s  DELTA  b1 09 06                             Stop success",
        "     0.0s  DELTA  b9 0a 01 12                          skipped",
    ]


def test_a_trace_without_times_is_shown_without_them() -> None:
    result = beehave.analyze(AERIAL)
    trace = parse_trace(
        HEADER + '{"node": 6, "status": "RUNNING"}\n{"node": 6, "status": "FAILURE"}\n'
    )

    run = replay(result.graph, result.tree, trace)

    assert run.to_text(hints=False) == "START -> Arm FAILED\n\nArm running\nArm FAILED\n"
    assert (
        run.to_frames_text().splitlines()[2]
        == "DELTA  b1 00 09                             Arm running"
    )
    assert len(run.frames(sync_period=1.0)) == 4


def test_a_trace_from_another_tree_is_replayed_and_says_so() -> None:
    result = beehave.analyze(AERIAL)
    trace = load_trace(MOBILE.parent / "traces" / "recovery.jsonl")

    run = replay(result.graph, result.tree, trace)

    assert run.different_tree
    assert run.unknown[0] == "charge_or_navigate"


def test_a_tree_hash_in_the_header_is_checked_when_there_is_no_graph_hash() -> None:
    result = beehave.analyze(AERIAL)
    lines = '{"node": 7, "status": "RUNNING"}\n'
    same = f'{{"beehave-trace": 1, "tree_hash": "{beehave.tree_hash(result.tree)}"}}\n'
    other = '{"beehave-trace": 1, "tree_hash": "sha256:00"}\n'

    assert not replay(result.graph, result.tree, parse_trace(same + lines)).different_tree
    run = replay(result.graph, result.tree, parse_trace(other + lines))
    assert run.different_tree
    assert [d.kind for d in run.unexplained] == [DeviationClass.DIFFERENT_TREE]
    assert " !> TakeOff running" in run.timeline()
    assert "1 different tree" in run.to_text()


# ----------------------------------------------------------------- frames ---


def test_the_frames_of_a_replay_decode_to_its_events() -> None:
    run = played("divert")
    decoder = Decoder(run.graph)

    received = [
        event for frame in run.frames(timestamps=True) for event in decoder.feed(frame.data)
    ]

    assert received == [
        {k: v for k, v in event.to_dict().items() if k in ("action", "status", "terminal", "t")}
        for event in run.events
    ]


def test_the_frames_are_shown_in_hexadecimal_with_the_byte_total() -> None:
    lines = played("nominal").to_frames_text().splitlines()

    assert lines[:4] == [
        "     0.0s  HELLO  b0 01 00 f2 e3 71 2b 76 91 cf 22 0a",
        "     0.0s  STATE  b2 ff 00 00",
        "     0.0s  DELTA  b1 00 09                             Arm running",
        "     2.0s  DELTA  b1 01 0a                             Arm success",
    ]
    assert lines[-3:] == [
        "   106.0s  DELTA  b1 0e 02                             SUCCESS",
        "",
        "37 frames, 261 bytes: 11 HELLO = 132, 11 STATE = 84, 15 DELTA = 45",
    ]


def snapshot_bytes(nodes: int, seconds: float, hertz: float) -> int:
    """One status byte per node of the tree, on every poll (the roadmap's baseline)."""
    return nodes * (int(seconds * hertz) + 1)


def test_bytes_on_the_link_for_the_drone_example() -> None:
    """The numbers of the comparison table in docs/guide/live-status.md."""
    run = played("nominal")
    nodes, seconds = 22, 106.0

    assert frame_summary(run.frames()) == (
        "37 frames, 261 bytes: 11 HELLO = 132, 11 STATE = 84, 15 DELTA = 45"
    )
    assert frame_summary(run.frames(sync_period=0)) == (
        "17 frames, 61 bytes: 1 HELLO = 12, 1 STATE = 4, 15 DELTA = 45"
    )
    assert frame_summary(run.frames(timestamps=True)).startswith("37 frames, 306 bytes")
    assert snapshot_bytes(nodes, seconds, 1) == 2354
    assert snapshot_bytes(nodes, seconds, 10) == 23342


def test_bytes_on_the_link_for_a_nav2_tree() -> None:
    """The numbers of the comparison table in docs/guide/live-status.md."""
    result = beehave.analyze(NAV2_TREE, NAV2_MODELS)
    assert (result.graph.node_count, len(result.graph.actions)) == (28, 11)

    run = replay(result.graph, result.tree, nav2_replanning_run(60))

    assert frame_summary(run.frames()) == (
        "139 frames, 572 bytes: 7 HELLO = 84, 7 STATE = 52, 125 DELTA = 436"
    )
    assert frame_summary(run.frames(sync_period=0)).startswith("127 frames, 452 bytes")
    assert snapshot_bytes(28, 60.0, 1) == 1708
    assert snapshot_bytes(28, 60.0, 10) == 16828
    # Replanning while driving is what the walk approximates in this tree today.
    assert len(run.deviations) == 61
    assert not run.unexplained


# -------------------------------------------------------------------- CLI ---

DRONE = str(AERIAL)
NOMINAL = str(TRACES / "nominal.jsonl")


def test_replay_prints_the_timeline_and_the_next_actions(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["replay", DRONE, "--trace", NOMINAL, "-q"]) == 0

    out = capsys.readouterr().out
    assert out.startswith("START -> Arm ok -> TakeOff ok -> ")
    assert (
        "     2.0s  TakeOff running\n             on success -> FlyToWaypoint if IsBatteryOK\n"
        in out
    )


def test_replay_can_hide_the_next_actions_and_use_operator_labels(
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = str(EXAMPLES / "beehave.yaml")
    args = ["replay", DRONE, "--trace", NOMINAL, "-q", "-c", config]

    assert main([*args, "--no-next", "--labels", "operator"]) == 0

    out = capsys.readouterr().out
    assert out.split("\n", 5)[2:5] == [
        "     0.0s  Arming the motors running",
        "             seen: battery not critical",
        "     2.0s  Arming the motors ok",
    ]
    assert "on success" not in out


def test_replay_events_are_json_lines_a_viewer_can_take(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["replay", DRONE, "--trace", NOMINAL, "-q", "-f", "events"]) == 0

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert events[0] == {
        "action": "a2",
        "status": "running",
        "seq": 0,
        "t": 0.0,
        "path": "mission_with_failsafe/mission/Arm",
    }
    assert events[-1] == {"terminal": "SUCCESS", "seq": 14, "t": 106.0}
    assert all(("action" in event) != ("terminal" in event) for event in events)


def test_replay_frames_and_their_options(capsys: pytest.CaptureFixture[str]) -> None:
    args = ["replay", DRONE, "--trace", NOMINAL, "-q", "-f", "frames"]

    assert main(args) == 0
    assert capsys.readouterr().out.endswith(
        "37 frames, 261 bytes: 11 HELLO = 132, 11 STATE = 84, 15 DELTA = 45\n"
    )
    assert main([*args, "--sync-period", "0", "--timestamps"]) == 0
    assert capsys.readouterr().out.endswith(
        "17 frames, 87 bytes: 1 HELLO = 12, 1 STATE = 5, 15 DELTA = 70\n"
    )


def test_replay_binary_is_the_raw_frames(
    tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    out = tmp_path / "run.bas"
    args = ["replay", DRONE, "--trace", NOMINAL, "-q", "-f", "binary", "--sync-period", "0"]

    assert main([*args, "-o", str(out)]) == 0
    assert capsysbinary.readouterr().out == b""
    assert main(args) == 0

    data = out.read_bytes()
    assert capsysbinary.readouterr().out == data
    assert len(data) == 61
    graph = beehave.analyze(AERIAL).graph
    assert Decoder(graph).feed(data)[-1] == {"terminal": "SUCCESS"}


def test_replay_writes_text_to_a_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "run.txt"

    assert main(["replay", DRONE, "--trace", NOMINAL, "-q", "-o", str(out)]) == 0

    assert out.read_text(encoding="utf-8").startswith("START -> Arm ok")
    assert capsys.readouterr().out == ""


def test_replay_reads_the_trace_from_standard_input(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = HEADER + '{"node": 6, "status": "SUCCESS"}\n'
    monkeypatch.setattr("sys.stdin.read", lambda: lines, raising=False)

    assert main(["replay", DRONE, "--trace", "-", "-q", "--no-next"]) == 0

    assert capsys.readouterr().out.startswith("START -> Arm ok\n")


def test_replay_exit_code_is_3_only_for_an_unexplained_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    odd = tmp_path / "odd.jsonl"
    odd.write_text(
        '{"beehave-trace": 1, "scheme": "name"}\n'
        '{"node": "Arm", "status": "SUCCESS"}\n{"node": "Disarm", "status": "RUNNING"}\n'
        '{"node": "Sequence", "status": "RUNNING"}\n{"node": "Hover", "status": "RUNNING"}\n',
        encoding="utf-8",
    )
    retry = str(TRACES / "retry.jsonl")
    tree = str(MOBILE.parent.parent / "manipulation" / "pick_and_place.xml")
    other = ["replay", tree, "--trace", str(MOBILE.parent / "traces" / "recovery.jsonl")]

    assert main(["replay", DRONE, "--trace", retry, "-q", "--exit-code"]) == 0
    assert main(["replay", DRONE, "--trace", str(odd), "--exit-code"]) == 3
    captured = capsys.readouterr()
    assert "START -> Arm ok !> Disarm running\n" in captured.out
    assert "! not an edge (unexplained): Arm success -> Disarm is not an edge" in captured.out
    assert "warning: the trace names nodes this tree does not have: Hover" in captured.err
    assert "[approximated]" not in captured.err  # the drone example is drawn exactly
    binary = ["-f", "binary", "-o", str(tmp_path / "odd.bas"), "-q"]
    assert main(["replay", DRONE, "--trace", str(odd), "--exit-code", *binary]) == 3
    assert main(other) == 0
    assert "the trace was recorded on another tree: its hash is not this tree's" in (
        capsys.readouterr().err
    )


def test_replay_warns_about_a_name_several_nodes_share(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = tmp_path / "names.jsonl"
    trace.write_text(
        '{"beehave-trace": 1, "scheme": "name"}\n'
        '{"node": "ComputePathToPose", "status": "RUNNING"}\n',
        encoding="utf-8",
    )
    nav2 = [str(NAV2_TREE), str(NAV2_MODELS)]

    assert main(["replay", *nav2, "--trace", str(trace)]) == 0

    err = capsys.readouterr().err
    assert "several nodes share a name, so its transitions were not used: ComputePathToPose" in err


def test_replay_reports_a_bad_trace_as_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{}\n", encoding="utf-8")

    assert main(["replay", DRONE, "--trace", str(bad)]) == 1

    assert f"beehave: error: {bad}:1: the first line is the header" in capsys.readouterr().err


def test_replay_needs_a_trace(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["replay", DRONE])

    assert exit_info.value.code == 2
    assert "--trace" in capsys.readouterr().err


# --------------------------------------- simplified guards and --raw-guards ---

# The tree, config and trace of "A guard with several alternatives" in the
# live status guide. uid: 1 Fallback, 2 SurveyArea, 5 IsBatteryLow, 7 IsGpsOK,
# 8 FlyHome, 9 Hover.
RETURN_HOME = """\
<root BTCPP_format="4" main_tree_to_execute="Survey">
  <BehaviorTree ID="Survey">
    <Fallback>
      <SurveyArea/>
      <Sequence>
        <Fallback>
          <IsBatteryLow/>
          <Inverter>
            <IsGpsOK/>
          </Inverter>
        </Fallback>
        <FlyHome/>
      </Sequence>
      <Hover/>
    </Fallback>
  </BehaviorTree>
  <TreeNodesModel>
    <Condition ID="IsBatteryLow"/>
    <Condition ID="IsGpsOK"/>
  </TreeNodesModel>
</root>
"""
RETURN_HOME_CONFIG = """\
ontology:
  actions:
    FlyHome: Flying home
  conditions:
    IsBatteryLow: battery low
    IsGpsOK: GPS OK
"""
GPS_LOST = (
    HEADER + '{"t": 0.0, "node": 1, "status": "RUNNING"}\n'
    '{"t": 0.0, "node": 2, "status": "RUNNING"}\n'
    '{"t": 30.0, "node": 2, "status": "FAILURE"}\n'
    '{"t": 30.0, "node": 5, "status": "FAILURE"}\n'
    '{"t": 30.0, "node": 7, "status": "FAILURE"}\n'
    '{"t": 30.0, "node": 8, "status": "RUNNING"}\n'
    '{"t": 70.0, "node": 8, "status": "SUCCESS"}\n'
    '{"t": 70.0, "node": 1, "status": "SUCCESS"}\n'
)


@pytest.fixture
def return_home(tmp_path: Path) -> list[str]:
    """The arguments of ``beehave replay`` for the tree with a merged guard."""
    (tmp_path / "survey.xml").write_text(RETURN_HOME, encoding="utf-8")
    (tmp_path / "beehave.yaml").write_text(RETURN_HOME_CONFIG, encoding="utf-8")
    (tmp_path / "gps_lost.jsonl").write_text(GPS_LOST, encoding="utf-8")
    trace, config = str(tmp_path / "gps_lost.jsonl"), str(tmp_path / "beehave.yaml")
    return ["replay", str(tmp_path / "survey.xml"), "--trace", trace, "-c", config]


def test_replay_writes_a_merged_guard_as_a_formula(
    return_home: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*return_home, "--exit-code"]) == 0

    assert capsys.readouterr().out == (
        "START -> SurveyArea FAILED -> FlyHome ok -> SUCCESS\n"
        "\n"
        "     0.0s  SurveyArea running\n"
        "             on success -> SUCCESS\n"
        "             on failure -> FlyHome if IsBatteryLow or not IsGpsOK\n"
        "             on failure -> Hover if not IsBatteryLow and IsGpsOK\n"
        "    30.0s  SurveyArea FAILED\n"
        "    30.0s  FlyHome running\n"
        "             seen: not IsGpsOK\n"
        "             on success -> SUCCESS\n"
        "             on failure -> Hover\n"
        "    70.0s  FlyHome ok\n"
        "    70.0s  SUCCESS\n"
    )


def test_replay_writes_the_formula_in_the_operators_words(
    return_home: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*return_home, "--labels", "operator"]) == 0

    out = capsys.readouterr().out
    assert "             on failure -> Flying home if battery low or not GPS OK\n" in out
    assert "             on failure -> Hover if not battery low and GPS OK\n" in out
    assert "             seen: not GPS OK\n" in out


def test_replay_with_raw_guards_follows_the_run_on_the_walks_graph(
    return_home: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*return_home, "--raw-guards", "--exit-code"]) == 0

    out = capsys.readouterr().out
    assert out.startswith("START -> SurveyArea FAILED -> FlyHome ok -> SUCCESS\n")
    # One next action per way through the tree, and the way the run took.
    assert (
        "             on failure -> FlyHome if IsBatteryLow\n"
        "             on failure -> Hover if not IsBatteryLow and IsGpsOK\n"
        "             on failure -> FlyHome if not IsBatteryLow and not IsGpsOK\n"
    ) in out
    assert "             seen: not IsBatteryLow and not IsGpsOK\n" in out


def test_both_guard_modes_give_the_same_events_and_frames_but_another_hello(
    return_home: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    outputs = {}
    for mode in ([], ["--raw-guards"]):
        for form in ("events", "frames"):
            assert main([*return_home, "-f", form, "--sync-period", "0", *mode]) == 0
            outputs[form, bool(mode)] = capsys.readouterr().out

    assert outputs["events", False] == outputs["events", True]
    merged, walked = (outputs["frames", raw].splitlines() for raw in (False, True))
    assert merged[1:] == walked[1:]
    assert merged[-1] == "7 frames, 31 bytes: 1 HELLO = 12, 1 STATE = 4, 5 DELTA = 15"
    # The graph hash covers the guards, so a receiver must hold the same graph.
    assert merged[0] != walked[0]
    assert merged[0].split()[1:5] == walked[0].split()[1:5] == ["HELLO", "b0", "01", "00"]


def test_a_contradicted_merged_guard_is_flagged_in_both_guard_modes(
    return_home: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The battery is fine and the GPS is fine, and FlyHome starts all the same.
    odd = GPS_LOST.replace('"node": 7, "status": "FAILURE"', '"node": 7, "status": "SUCCESS"')
    (tmp_path / "gps_lost.jsonl").write_text(odd, encoding="utf-8")

    for mode in ([], ["--raw-guards"]):
        assert main([*return_home, "--exit-code", "--no-next", "-q", *mode]) == 3
        out = capsys.readouterr().out
        assert "START -> SurveyArea FAILED !> FlyHome ok -> SUCCESS\n" in out
        assert (
            "! not an edge (unexplained): SurveyArea failure -> FlyHome: "
            "the run shows that IsBatteryLow and not IsGpsOK did not hold\n"
        ) in out


def test_a_graph_hash_made_in_the_other_guard_mode_is_not_another_tree(tmp_path: Path) -> None:
    (tmp_path / "survey.xml").write_text(RETURN_HOME, encoding="utf-8")
    merged = beehave.analyze(tmp_path / "survey.xml")
    walked = beehave.analyze(tmp_path / "survey.xml", simplify=False)
    hashes = {beehave.graph_hash(merged.graph), beehave.graph_hash(walked.graph)}
    assert len(hashes) == 2

    for graph_hash in hashes:
        header = f'{{"beehave-trace": 1, "graph_hash": "{graph_hash}"}}\n'
        trace = parse_trace(GPS_LOST.replace(HEADER, header))
        for result in (merged, walked):
            assert not replay(result.graph, result.tree, trace).different_tree
    # Without the tree, the walk's graph cannot be made from the simplified one.
    header = f'{{"beehave-trace": 1, "graph_hash": "{beehave.graph_hash(walked.graph)}"}}\n'
    trace = parse_trace(GPS_LOST.replace(HEADER, header))
    assert replay(merged.graph, None, trace).different_tree
    assert not replay(walked.graph, None, trace).different_tree


# ------------------------------------------------------- hostile traces ---

TWO_ACTIONS = (
    '<root BTCPP_format="3"><BehaviorTree ID="Main"><Sequence><Action ID="Takeoff"/>'
    '<Action ID="Land"/></Sequence></BehaviorTree></root>'
)
NAMES = '{"beehave-trace": 1, "scheme": "name"}\n'


@pytest.mark.parametrize("t", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_a_time_that_is_not_a_finite_number_is_refused(t: str) -> None:
    text = HEADER + f'{{"t": {t}, "node": 6, "status": "RUNNING"}}\n'

    with pytest.raises(TraceError, match="trace:2: t must be a finite number of seconds"):
        parse_trace(text)


def _two_action_run(*times: float) -> Replay:
    graph = beehave.build_graph(beehave.flatten(beehave.parse_string(TWO_ACTIONS)))
    steps = [("Takeoff", "RUNNING"), ("Takeoff", "SUCCESS"), ("Land", "RUNNING")]
    lines = [
        json.dumps({"node": node, "status": status, "t": t})
        for (node, status), t in zip(steps, times, strict=True)
    ]
    return replay(graph, None, parse_trace(NAMES + "\n".join(lines) + "\n"))


def test_a_long_gap_in_the_trace_is_one_sync_not_one_per_period() -> None:
    # From 0 to a Unix time: 170 million sync periods went by.
    run = _two_action_run(0.0, 1.7e9, 1.7e9 + 1)

    frames = run.frames(sync_period=10.0)

    assert [frame.kind for frame in frames] == [
        "HELLO",
        "STATE",
        "DELTA",
        "HELLO",
        "STATE",
        "DELTA",
        "DELTA",
    ]
    assert frames[3].t == frames[4].t == 1.7e9  # the last time the timer fired


def test_the_one_sync_of_a_long_gap_is_at_the_last_time_the_timer_fired() -> None:
    run = _two_action_run(0.0, 1e9 + 25.0, 1e9 + 29.0)

    frames = run.frames(sync_period=10.0)

    assert [frame.t for frame in frames if frame.kind == "HELLO"] == [0.0, 1e9 + 20.0]


def test_an_ordinary_gap_has_one_sync_per_period() -> None:
    run = _two_action_run(0.0, 25.0, 29.0)

    frames = run.frames(sync_period=10.0)

    assert [frame.t for frame in frames if frame.kind == "HELLO"] == [0.0, 10.0, 20.0]


def test_a_replay_has_a_bounded_number_of_periodic_syncs() -> None:
    # Two gaps of 6,000 periods: the first is sent in full, the second is one pair.
    run = _two_action_run(0.0, 60_000.0, 120_000.0)

    frames = run.frames(sync_period=10.0)

    assert sum(frame.kind == "HELLO" for frame in frames) == 1 + 6_000 + 1
    assert frames[-2].t == 120_000.0


def test_times_at_the_ends_of_the_float_range_do_not_loop_or_overflow() -> None:
    run = _two_action_run(0.0, 1e308, -1e308)

    frames = run.frames(sync_period=10.0, timestamps=True)

    assert len(frames) <= 9
    assert Decoder(run.graph).feed(b"".join(frame.data for frame in frames))


@pytest.mark.parametrize("period", ["nan", "inf", "-1"])
def test_replay_refuses_a_sync_period_that_is_not_a_finite_positive_number(
    period: str, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["replay", DRONE, "--trace", NOMINAL, "-f", "frames", f"--sync-period={period}"]

    with pytest.raises(SystemExit) as info:
        main(args)

    assert info.value.code == 2
    assert "--sync-period: must be a finite number of seconds, 0 or more" in capsys.readouterr().err


def test_a_trace_line_nested_too_deeply_is_a_trace_error() -> None:
    text = HEADER + "[" * 100_000 + "]" * 100_000 + "\n"

    # A clean error either way: Python up to 3.13 gives up on the nesting, and
    # Python 3.14 reads the line and finds that it is not an object.
    with pytest.raises(TraceError, match=r"trace:2: "):
        parse_trace(text)


def test_a_number_with_thousands_of_digits_is_a_trace_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # What Python does since it limits the digits of a number it reads from text.
    def too_long(_text: str) -> object:
        raise ValueError("Exceeds the limit (4300 digits) for integer string conversion")

    monkeypatch.setattr("beehave.live.trace.json.loads", too_long)
    text = HEADER + '{"node": ' + "9" * 5000 + ', "status": "RUNNING"}\n'

    with pytest.raises(TraceError, match=r"trace:1: not a trace line \(a number in it is too"):
        parse_trace(text)


def test_a_trace_file_that_is_not_utf8_is_a_trace_error(tmp_path: Path) -> None:
    path = tmp_path / "run.jsonl"
    path.write_bytes(b'{"beehave-trace": 1}\n\xff\n')

    with pytest.raises(TraceError, match=r"cannot read the trace .*: it is not UTF-8"):
        load_trace(path)


def test_the_timeline_of_a_long_run_is_written_in_one_pass() -> None:
    # An action that starts and is halted 15,000 times in one run: looking for its
    # open step among all the steps so far, each time, took 13 s.
    graph = beehave.build_graph(beehave.flatten(beehave.parse_string(TWO_ACTIONS)))
    lines = ['{"node": "Land", "status": "RUNNING"}', '{"node": "Land", "status": "IDLE"}'] * 15_000
    run = replay(graph, None, parse_trace(NAMES + "\n".join(lines) + "\n"))
    started = time.perf_counter()

    timeline = run.timeline()

    assert time.perf_counter() - started < 5.0
    assert timeline.count(" !> Land halted") == 15_000
