"""The ``beehave`` command line."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import TYPE_CHECKING
from xml.sax.saxutils import quoteattr

import pytest

from beehave import __version__
from beehave.cli import main
from tests.conftest import EXAMPLES

if TYPE_CHECKING:
    from pathlib import Path

DRONE = str(EXAMPLES / "aerial" / "drone_mission.xml")


def test_graph_defaults_to_text(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["graph", DRONE, "--quiet"]) == 0

    out = capsys.readouterr().out
    assert out.startswith("START --[IsBatteryCritical]--> LandNow\n")


@pytest.mark.parametrize(
    ("fmt", "marker"),
    [("mermaid", "flowchart TD"), ("dot", 'digraph "DroneMission" {'), ("json", '"schema"')],
)
def test_graph_formats(fmt: str, marker: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["graph", DRONE, "-f", fmt, "-q"]) == 0

    assert marker in capsys.readouterr().out


def test_graph_writes_to_a_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "g.mmd"

    assert main(["graph", DRONE, "-f", "mermaid", "-o", str(out), "-q"]) == 0

    assert "%% Beehave action graph" in out.read_text(encoding="utf-8")
    assert capsys.readouterr().out == ""


def test_diagnostics_go_to_stderr(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree = tmp_path / "tree.xml"
    tree.write_text(
        '<root><BehaviorTree ID="T"><Timeout name="limit" msec="100"><A/></Timeout>'
        "</BehaviorTree></root>",
        encoding="utf-8",
    )

    assert main(["graph", str(tree)]) == 0

    err = capsys.readouterr().err
    assert 'warning: Timeout "limit": can also fail when time runs out' in err
    assert "[approximated]" in err


def test_quiet_hides_diagnostics(capsys: pytest.CaptureFixture[str]) -> None:
    main(["graph", DRONE, "-q"])

    assert capsys.readouterr().err == ""


def test_stats(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["stats", DRONE, "-q"]) == 0

    assert "reduction      55%" in capsys.readouterr().out


def test_stats_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["stats", DRONE, "--json", "-q"]) == 0

    assert json.loads(capsys.readouterr().out)["actions"] == 10


def test_trees_lists_every_tree_and_marks_the_main_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["trees", DRONE]) == 0

    assert capsys.readouterr().out == "DroneMission (main)\nReturnToLaunch\n"


def test_tree_option_selects_a_tree(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["graph", DRONE, "-t", "ReturnToLaunch", "-q"]) == 0

    assert capsys.readouterr().out.startswith("START --> FlyHome\n")


def test_config_file_is_used(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(
        '<root><BehaviorTree ID="T"><Sequence><Ok/><Go/></Sequence></BehaviorTree></root>'
    )
    config = tmp_path / "beehave.yaml"
    config.write_text("conditions: [Ok]\n")

    assert main(["graph", str(tree), "-c", str(config)]) == 0

    assert capsys.readouterr().out.startswith("START --[Ok]--> Go\n")


def test_config_in_the_working_directory_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "t.xml").write_text(
        '<root><BehaviorTree ID="T"><Sequence><Ok/><Go/></Sequence></BehaviorTree></root>'
    )
    (tmp_path / "beehave.yaml").write_text("conditions: [Ok]\n")
    monkeypatch.chdir(tmp_path)

    assert main(["graph", "t.xml"]) == 0

    assert capsys.readouterr().out.startswith("START --[Ok]--> Go\n")


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        (
            (
                "<root><BehaviorTree ID='T'><Sequence memory='true'><A/></Sequence>"
                "</BehaviorTree></root>"
            ),
            "looks like py_trees XML",
        ),
        ("<root><BehaviorTree ID='T'><SubTree ID='Nope'/></BehaviorTree></root>", "'Nope'"),
        ("<root><BehaviorTree ID='T'><A></root>", "not well-formed"),
    ],
)
def test_bad_input_exits_with_one(
    xml: str, message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(xml)

    assert main(["graph", str(tree)]) == 1

    err = capsys.readouterr().err
    assert err.startswith("beehave: error: ")
    assert message in err


def test_missing_file_exits_with_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["graph", str(tmp_path / "nope.xml")]) == 1

    assert "cannot read" in capsys.readouterr().err


def test_bad_config_exits_with_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = tmp_path / "c.yaml"
    config.write_text("conditions: 3\n")

    assert main(["graph", DRONE, "-c", str(config)]) == 1

    assert "must be a list" in capsys.readouterr().err


def test_usage_errors_exit_with_two() -> None:
    with pytest.raises(SystemExit) as info:
        main(["graph"])
    assert info.value.code == 2


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_module_entry_point() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "beehave", "trees", DRONE],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout.startswith("DroneMission (main)")


def test_graph_reads_bt_cpp_v4(capsys: pytest.CaptureFixture[str]) -> None:
    drone_v4 = str(EXAMPLES / "aerial" / "drone_mission_v4.xml")

    assert main(["graph", drone_v4, "-q"]) == 0

    assert capsys.readouterr().out.startswith("START --[IsBatteryCritical]--> LandNow\n")


_MERGEABLE = (
    '<root><BehaviorTree ID="T"><Sequence><Fallback><Ok/><Fine/></Fallback><A/></Sequence>'
    "</BehaviorTree></root>"
)


@pytest.fixture
def mergeable(tmp_path: Path) -> list[str]:
    tree = tmp_path / "t.xml"
    tree.write_text(_MERGEABLE, encoding="utf-8")
    config = tmp_path / "beehave.yaml"
    config.write_text("conditions: [Ok, Fine]\n", encoding="utf-8")
    return [str(tree), "-c", str(config), "-q"]


def test_graph_simplifies_guards_by_default(
    mergeable: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["graph", *mergeable]) == 0

    assert capsys.readouterr().out.splitlines()[:2] == [
        "START --[Ok or Fine]--> A",
        "START --[not Ok and not Fine]--> FAILURE",
    ]


def test_raw_guards_keeps_one_edge_per_way_through_the_tree(
    mergeable: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["graph", *mergeable, "--raw-guards"]) == 0

    assert capsys.readouterr().out.splitlines()[:3] == [
        "START --[Ok]--> A",
        "START --[not Ok and Fine]--> A",
        "START --[not Ok and not Fine]--> FAILURE",
    ]


def test_raw_guards_changes_the_json_mode_and_the_graph_hash(
    mergeable: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(["graph", *mergeable, "-f", "json"])
    simplified = json.loads(capsys.readouterr().out)
    main(["graph", *mergeable, "-f", "json", "--raw-guards"])
    raw = json.loads(capsys.readouterr().out)

    assert (simplified["guards"], raw["guards"]) == ("simplified", "raw")
    assert (len(simplified["edges"]), len(raw["edges"])) == (4, 5)
    assert simplified["graph_hash"] != raw["graph_hash"]
    assert simplified["tree_hash"] == raw["tree_hash"]


def test_stats_take_raw_guards_too(
    mergeable: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["stats", *mergeable]) == 0
    assert "transitions    4\nlongest guard  2 terms (simplified)\n" in capsys.readouterr().out

    assert main(["stats", *mergeable, "--raw-guards"]) == 0
    assert "transitions    5\nlongest guard  2 terms (not simplified)\n" in capsys.readouterr().out


def test_ids_do_not_take_raw_guards(mergeable: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["ids", *mergeable, "--raw-guards"])

    assert exit_info.value.code == 2


# ------------------------------------------- hostile names on a terminal ---

FORGED = "a\n::error file=README.md,line=1::forged annotation"
TITLE = "\x1b]0;pwned title\x07\x1b[2K\rbeehave: all steps explained\x1b[8m"


def _no_control(text: str) -> None:
    """Only the line breaks Beehave wrote, and every line is one of Beehave's."""
    assert not re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029]", text), repr(text)
    assert not any(line.startswith("::") for line in text.split("\n")), text


@pytest.fixture
def hostile(tmp_path: Path) -> list[str]:
    """A tree whose ID and names carry line breaks and C1 controls, and a config with ESC."""
    tree = tmp_path / "t.xml"
    tree.write_text(
        f"<root><BehaviorTree ID={quoteattr('M' + FORGED)}><Sequence>"
        f"<Action ID='Takeoff' name={quoteattr(FORGED)} speed='1&#x9b;2J'/>"
        "<Action ID='Land' name='x&#x9b;2Jy&#x85;z'/>"
        "<RetryUntilSuccessful num_attempts='{n}'><Action ID='Hover'/></RetryUntilSuccessful>"
        "</Sequence></BehaviorTree></root>",
        encoding="utf-8",
    )
    config = tmp_path / "beehave.yaml"
    config.write_text(
        'ontology:\n  actions:\n    Takeoff: {label: "\\e[31mRED\\e]0;title\\a \\x9b2J", '
        'phase: "P\\nfake line"}\n    Land: {label: "down", phase: "P\\nfake line"}\n',
        encoding="utf-8",
    )
    return [str(tree), "-c", str(config)]


@pytest.mark.parametrize(
    "command",
    [
        ["graph"],
        ["graph", "--labels", "operator"],
        ["graph", "--view", "phases"],
        ["graph", "--view", "phases", "--labels", "operator"],
        ["graph", "-f", "mermaid", "--labels", "operator"],
        ["graph", "-f", "mermaid", "--view", "phases"],
        ["graph", "-f", "dot", "--labels", "operator"],
        ["graph", "-f", "dot", "--view", "phases"],
        ["trees"],
        ["ids"],
        ["stats"],
        ["lint"],
        ["lint", "--labels", "operator"],
    ],
)
def test_names_cannot_send_control_characters_or_start_a_line(
    command: list[str], hostile: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([command[0], *hostile, *command[1:]]) == 0

    captured = capsys.readouterr()
    shown = captured.out + captured.err
    assert "forged annotation" in shown or "\\x1b[31mRED" in shown  # the name is still there
    _no_control(captured.out)
    _no_control(captured.err)


def test_the_text_graph_shows_control_characters_as_text(
    hostile: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["graph", *hostile, "-q"]) == 0

    out = capsys.readouterr().out
    assert "START --> a\\n::error file=README.md,line=1::forged annotation\n" in out
    assert "--[success]--> x\\x9b2Jy\\x85z\n" in out


def test_a_warning_is_one_line_whatever_the_tree_says(
    hostile: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["graph", *hostile]) == 0

    err = capsys.readouterr().err
    assert err.count("\n") == err.count("beehave: ") == 1
    assert "[approximated]" in err


def test_an_error_is_one_line_whatever_the_tree_says(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(
        f"<root><BehaviorTree ID='M'><SubTree ID={quoteattr(FORGED)}/></BehaviorTree></root>",
        encoding="utf-8",
    )

    assert main(["graph", str(tree)]) == 1

    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert "subtree 'a\\n::error file=README.md,line=1::forged annotation' is not defined" in err


def test_diff_text_cannot_send_control_characters_or_start_a_line(
    hostile: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = tmp_path / "old.xml"
    old.write_text("<root><BehaviorTree ID='M'><Action ID='A'/></BehaviorTree></root>", "utf-8")

    assert main(["diff", str(old), hostile[0], "-t", "M" + FORGED]) == 1  # no such tree in old
    _no_control(capsys.readouterr().err)
    old.write_text(
        f"<root><BehaviorTree ID={quoteattr('M' + FORGED)}><Action ID='A'/></BehaviorTree></root>",
        "utf-8",
    )
    assert main(["diff", str(old), hostile[0]]) == 0

    captured = capsys.readouterr()
    assert "+ action Sequence/a\\n::error" in captured.out
    assert "ports {speed=1\\x9b2J}" not in captured.out  # added actions list no ports
    _no_control(captured.out)
    _no_control(captured.err)


@pytest.mark.parametrize("fmt", ["text", "frames"])
def test_replay_cannot_send_control_characters_from_a_trace_or_a_tree(
    fmt: str, hostile: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = tmp_path / "run.jsonl"
    lines = [
        {"beehave-trace": 1, "scheme": "name"},
        {"node": TITLE, "status": "RUNNING"},
        {"node": FORGED, "status": "RUNNING", "t": 0},
        {"node": FORGED, "status": "SUCCESS", "t": 1},
        {"node": "x\x9b2Jy\x85z", "status": "RUNNING", "t": 1},
    ]
    trace.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")

    assert main(["replay", *hostile, "--trace", str(trace), "-f", fmt]) == 0

    captured = capsys.readouterr()
    assert "a\\n::error file=README.md" in captured.out
    assert "does not have: \\x1b]0;pwned title\\x07\\x1b[2K\\rbeehave: all steps" in captured.err
    _no_control(captured.out)
    _no_control(captured.err)


# -------------------------------------------- no traceback on bad input ---


@pytest.mark.parametrize(
    "command",
    [
        ["graph", DRONE],
        ["graph", DRONE, "-f", "json"],
        ["lint", DRONE, "-q"],
        ["diff", DRONE, DRONE],
        ["replay", DRONE, "--trace", str(EXAMPLES / "aerial" / "traces" / "nominal.jsonl"), "-q"],
        [
            "replay",
            DRONE,
            "--trace",
            str(EXAMPLES / "aerial" / "traces" / "nominal.jsonl"),
            "-q",
            "-f",
            "binary",
        ],
        ["schema"],
    ],
)
def test_an_output_file_that_cannot_be_written_is_an_error_not_a_traceback(
    command: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "missing" / "out.txt"

    assert main([*command, "-o", str(out)]) == 1

    err = capsys.readouterr().err.splitlines()[-1]
    assert err.startswith(f"beehave: error: cannot write {out}: ")
    assert "No such file or directory" in err


def test_a_tree_nested_too_deeply_for_a_later_step_is_an_error_not_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = tmp_path / "t.xml"
    body = "<ReactiveSequence><Condition ID='C'/>" * 250 + "<A/>" + "</ReactiveSequence>" * 250
    tree.write_text(f"<root><BehaviorTree ID='M'>{body}</BehaviorTree></root>", encoding="utf-8")

    assert main(["graph", str(tree)]) == 1
    assert capsys.readouterr().err == "beehave: error: tree 'M' is nested too deeply to analyse\n"
    assert main(["trees", str(tree)]) == 0


def test_running_out_of_stack_anywhere_is_an_error_not_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def out_of_stack(*_args: object, **_kwargs: object) -> None:
        raise RecursionError

    monkeypatch.setattr("beehave.cli.find_gaps", out_of_stack)

    assert main(["lint", DRONE, "-q"]) == 1
    assert capsys.readouterr().err == (
        "beehave: error: the input is nested too deeply to analyse\n"
    )


def test_a_tree_in_an_encoding_the_parser_cannot_read_is_an_error_not_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = tmp_path / "t.xml"
    tree.write_text(
        '<?xml version="1.0" encoding="UTF-7"?><root><BehaviorTree ID="M"><A/></BehaviorTree>'
        "</root>",
        encoding="ascii",
    )

    for command in ("graph", "trees", "lint", "stats", "ids"):
        assert main([command, str(tree)]) == 1
        assert "t.xml:1: cannot read the XML in the encoding" in capsys.readouterr().err
