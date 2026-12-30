"""The MCP server: its tools, and the folder it may read."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest

pytest.importorskip("mcp", reason="the mcp extra needs Python 3.11 or newer")

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from beehave.mcp import build_server
from tests.helpers import EXAMPLES, tree_xml

if TYPE_CHECKING:
    from pathlib import Path

DRONE = "aerial/drone_mission.xml"


def call(root: Path, tool: str, **arguments: Any) -> Any:
    """Call one tool and return the JSON it answered with."""
    server = build_server(root)
    result = asyncio.run(server.call_tool(tool, arguments))
    assert isinstance(result, CallToolResult)
    block = result.content[0]
    assert isinstance(block, TextContent)
    return json.loads(block.text)


def test_lists_the_tools() -> None:
    tools = asyncio.run(build_server(EXAMPLES).list_tools())

    assert [tool.name for tool in tools] == [
        "list_trees",
        "analyze_tree",
        "after_failure",
        "lint_tree",
        "diff_trees",
    ]
    assert all(tool.description for tool in tools)


def test_list_trees_names_the_main_tree() -> None:
    answer = call(EXAMPLES, "list_trees", files=[DRONE])

    assert answer["main_tree"] == "DroneMission"
    assert "ReturnToLaunch" in answer["trees"]


def test_analyze_tree_answers_the_action_graph() -> None:
    answer = call(EXAMPLES, "analyze_tree", files=[DRONE])

    assert answer["schema"] == "beehave.action-graph"
    assert answer["tree"] == "DroneMission"
    assert "LandNow" in [node["label"] for node in answer["nodes"]]
    # examples/beehave.yaml has an ontology, so the server found the config.
    assert any(node.get("operator") for node in answer["nodes"])


def test_analyze_tree_takes_a_tree_id() -> None:
    assert call(EXAMPLES, "analyze_tree", files=[DRONE], tree="ReturnToLaunch")["tree"] == (
        "ReturnToLaunch"
    )


def test_after_failure_follows_the_recovery() -> None:
    answer = call(EXAMPLES, "after_failure", files=[DRONE], action="FlyHome")

    assert answer["outcome"] == "failure"
    assert answer["action"]["label"] == "FlyHome"
    assert [edge["to"] for edge in answer["transitions"]] == ["a7"]
    assert answer["action"]["id"] != "a7"


def test_after_failure_takes_a_vertex_id() -> None:
    graph = call(EXAMPLES, "analyze_tree", files=[DRONE])
    first = next(node["id"] for node in graph["nodes"] if node["label"] == "FlyHome")

    assert call(EXAMPLES, "after_failure", files=[DRONE], action=first)["action"]["label"] == (
        "FlyHome"
    )


def test_after_failure_names_the_actions_it_knows() -> None:
    with pytest.raises(ToolError, match=r"no action 'Hover'.*Arm"):
        call(EXAMPLES, "after_failure", files=[DRONE], action="Hover")


def test_after_failure_refuses_an_ambiguous_name(tmp_path: Path) -> None:
    body = '<Sequence><Fly name="first"/><Fly name="second"/></Sequence>'
    (tmp_path / "two.xml").write_text(tree_xml(body), encoding="utf-8")

    with pytest.raises(ToolError, match=r"is several actions.*first.*second"):
        call(tmp_path, "after_failure", files=["two.xml"], action="Fly")


def test_lint_tree_reports_findings() -> None:
    answer = call(EXAMPLES, "lint_tree", files=[DRONE])

    assert answer["schema"] == "beehave.gap-report"
    assert isinstance(answer["findings"], list)


def test_diff_trees_compares_two_files(tmp_path: Path) -> None:
    body = "<Sequence><Arm/><TakeOff/></Sequence>"
    (tmp_path / "old.xml").write_text(tree_xml(body), encoding="utf-8")
    (tmp_path / "new.xml").write_text(tree_xml("<Sequence><Arm/></Sequence>"), encoding="utf-8")

    answer = call(tmp_path, "diff_trees", old="old.xml", new="new.xml")

    assert answer["changed"] is True
    assert "TakeOff" in json.dumps(answer)


@pytest.mark.parametrize(
    "path",
    ["../pyproject.toml", "aerial/../../pyproject.toml", "/etc/hostname"],
)
def test_refuses_a_path_outside_the_root(path: str) -> None:
    with pytest.raises(ToolError, match="outside the folder this server reads"):
        call(EXAMPLES, "list_trees", files=[path])


def test_refuses_a_symlink_that_leaves_the_root(tmp_path: Path) -> None:
    (tmp_path / "away").symlink_to(EXAMPLES / "aerial" / "drone_mission.xml")

    with pytest.raises(ToolError, match="outside the folder this server reads"):
        call(tmp_path, "list_trees", files=["away"])


def test_refuses_an_empty_file_list() -> None:
    with pytest.raises(ToolError, match="at least one tree file"):
        call(EXAMPLES, "list_trees", files=[])


def test_a_tree_that_cannot_be_read_is_reported(tmp_path: Path) -> None:
    (tmp_path / "broken.xml").write_text("<root><BehaviorTree", encoding="utf-8")

    with pytest.raises(ToolError, match=r"broken\.xml"):
        call(tmp_path, "analyze_tree", files=["broken.xml"])


def test_the_tools_keep_their_arguments() -> None:
    tools = {tool.name: tool for tool in asyncio.run(build_server(EXAMPLES).list_tools())}

    assert set(tools["after_failure"].input_schema["properties"]) == {"files", "action", "tree"}
    assert tools["after_failure"].annotations is not None
    assert tools["after_failure"].annotations.read_only_hint is True
