"""Graph diff: what changed between the action graphs of two trees (QM4)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from xml.sax.saxutils import quoteattr

import pytest

import beehave
from beehave.cli import main
from beehave.config import Config
from beehave.diff import GraphDiff, TransitionScore, VertexKey, diff_graphs
from beehave.flatten import flatten
from beehave.parsers import parse_string
from beehave.simplify import simplify_guards
from beehave.walk import build_graph
from tests.conftest import EXAMPLES
from tests.unit.test_escape import assert_inert

if TYPE_CHECKING:
    from pathlib import Path

    from beehave.graph import ActionGraph

CONFIG = Config(conditions=frozenset({"IsReady", "IsClear"}))

OLD = """
<Sequence>
  <IsReady/>
  <Arm/>
  <TakeOff altitude="10"/>
  <Fallback name="work">
    <Survey/>
    <ReturnHome/>
  </Fallback>
</Sequence>
"""


def graph(body: str) -> ActionGraph:
    xml = f'<root><BehaviorTree ID="Mission">{body}</BehaviorTree></root>'
    return build_graph(flatten(parse_string(xml, config=CONFIG)))


def diff(old: str, new: str) -> GraphDiff:
    return diff_graphs(graph(old), graph(new))


def action(path: str) -> VertexKey:
    return VertexKey(path=path)


def test_a_graph_has_no_diff_with_itself() -> None:
    result = diff(OLD, OLD)

    assert not result.changed
    assert result.to_text() == "no change\n"
    assert result.score == TransitionScore(matched=10, old=10, new=10)
    assert (result.score.precision, result.score.recall, result.score.f1) == (1.0, 1.0, 1.0)


def test_actions_are_matched_by_path_not_by_display_id() -> None:
    # One action added at the top shifts every display ID and runtime id.
    result = diff(OLD, OLD.replace("<IsReady/>", "<IsReady/><Calibrate/>"))

    assert result.added_actions == (action("Sequence/Calibrate"),)
    assert result.removed_actions == ()
    assert result.changed_actions == ()
    assert result.to_text().splitlines() == [
        "+ action Sequence/Calibrate",
        "+ START --[IsReady]--> Sequence/Calibrate",
        "+ Sequence/Calibrate --[success]--> Sequence/Arm",
        "+ Sequence/Calibrate --[failure]--> FAILURE",
        "- START --[IsReady]--> Sequence/Arm",
        "transitions: 9 of 10 kept, 12 now; precision 0.75, recall 0.90, F1 0.82",
    ]


def test_changed_ports_and_notes_are_reported_per_field() -> None:
    new = OLD.replace('altitude="10"', 'altitude="15"').replace(
        "<Survey/>", '<RetryUntilSuccessful num_attempts="3"><Survey/></RetryUntilSuccessful>'
    )

    result = diff(OLD, new)

    assert [(c.key.path, dict(c.changes)) for c in result.changed_actions] == [
        ("Sequence/TakeOff", {"ports": ({"altitude": "10"}, {"altitude": "15"})}),
    ]
    # Survey moved under a decorator: its path changed.
    assert result.removed_actions == (action("Sequence/work/Survey"),)
    assert result.added_actions == (action("Sequence/work/RetryUntilSuccessful/Survey"),)


def test_a_renamed_node_is_removed_and_added() -> None:
    result = diff(OLD, OLD.replace("<Arm/>", '<Arm name="arm_motors"/>'))

    assert result.removed_actions == (action("Sequence/Arm"),)
    assert result.added_actions == (action("Sequence/arm_motors"),)


def test_an_action_that_only_moved_is_not_a_change() -> None:
    new = OLD.replace("<Arm/>", '<Sequence name="prepare"><Arm/></Sequence>')

    result = diff(OLD, new)

    assert result.moved_actions == ((action("Sequence/Arm"), action("Sequence/prepare/Arm")),)
    assert not result.changed
    assert result.to_text() == "> action Sequence/Arm moved to Sequence/prepare/Arm\nno change\n"
    assert result.to_markdown().endswith(
        "No change to the action graph.\n\n**Actions moved** (path changed only)\n\n"
        "- `Sequence/Arm` → `Sequence/prepare/Arm`\n"
    )
    assert result.to_dict()["actions"]["moved"] == [
        {
            "from": {"path": "Sequence/Arm", "label": "Arm"},
            "to": {"path": "Sequence/prepare/Arm", "label": "Arm"},
        }
    ]


def test_moves_that_are_ambiguous_are_a_removal_and_an_addition() -> None:
    old = "<Fallback><Sequence><Act/></Sequence><Sequence><Act/></Sequence></Fallback>"
    new = "<Fallback><Inverter><Act/></Inverter><Act/><Act/></Fallback>"

    result = diff(old, new)

    assert result.moved_actions == ()
    assert len(result.removed_actions) == 2


def test_a_moved_action_is_named_by_its_new_path_in_other_changes() -> None:
    new = OLD.replace("<Arm/>", '<Sequence name="prepare"><Arm/><Check/></Sequence>')

    result = diff(OLD, new)

    assert result.moved_actions == ((action("Sequence/Arm"), action("Sequence/prepare/Arm")),)
    assert "+ Sequence/prepare/Arm --[success]--> Sequence/prepare/Check" in result.to_text()


def test_a_changed_label_on_the_same_path() -> None:
    old = '<Sequence><Act name="go"/></Sequence>'
    new = '<Sequence><Move name="go"/></Sequence>'

    result = diff(old, new)

    assert [dict(c.changes) for c in result.changed_actions] == [{"type": ("Act", "Move")}]


def test_a_step_whose_guard_changed_is_one_change() -> None:
    result = diff(OLD, OLD.replace("<IsReady/>", "<IsClear/>"))

    assert (result.added_transitions, result.removed_transitions) == ((), ())
    assert [(str(c.source), c.outcome, str(c.target)) for c in result.changed_guards] == [
        ("START", None, "Sequence/Arm"),
        ("START", None, "FAILURE"),
    ]
    assert result.to_text().splitlines()[:4] == [
        "~ START --> Sequence/Arm: guard - [IsReady]",
        "~ START --> Sequence/Arm: guard + [IsClear]",
        "~ START --> FAILURE: guard - [not IsReady]",
        "~ START --> FAILURE: guard + [not IsClear]",
    ]


def test_ends_and_actions_that_become_unreachable() -> None:
    new = OLD.replace("<Survey/>", "<ForceSuccess><Survey/></ForceSuccess>")

    result = diff(OLD, new)

    assert result.became_unreachable == (action("Sequence/work/ReturnHome"),)
    assert result.became_reachable == ()
    assert "! Sequence/work/ReturnHome became unreachable" in result.to_text()

    back = diff(new, OLD)
    assert back.became_reachable == (action("Sequence/work/ReturnHome"),)


def test_a_terminal_that_becomes_unreachable() -> None:
    result = diff(
        "<Sequence><A/><B/></Sequence>",
        "<ForceSuccess><Sequence><A/><B/></Sequence></ForceSuccess>",
    )

    assert result.became_unreachable == (VertexKey(terminal="FAILURE"),)


def test_the_diff_reads_both_ways() -> None:
    new = OLD.replace("<ReturnHome/>", "<Land/>")
    forward, backward = diff(OLD, new), diff(new, OLD)

    assert forward.added_actions == backward.removed_actions
    assert forward.added_transitions == backward.removed_transitions
    assert (forward.score.precision, forward.score.recall) == (
        backward.score.recall,
        backward.score.precision,
    )


def test_score_of_empty_graphs() -> None:
    score = TransitionScore(matched=0, old=0, new=0)
    disjoint = TransitionScore(matched=0, old=2, new=3)

    assert (score.precision, score.recall, score.f1) == (1.0, 1.0, 1.0)
    assert (disjoint.precision, disjoint.recall, disjoint.f1) == (0.0, 0.0, 0.0)


def test_json_document() -> None:
    result = diff(OLD, OLD.replace('altitude="10"', 'altitude="15"').replace("<IsReady/>", ""))

    data = result.to_dict()

    assert data["schema"] == "beehave.graph-diff"
    assert data["version"] == 1
    assert data["changed"] is True
    assert data["old"]["graph_hash"] == beehave.graph_hash(graph(OLD))
    assert data["actions"]["changed"] == [
        {
            "path": "Sequence/TakeOff",
            "label": "TakeOff",
            "changes": {"ports": {"old": {"altitude": "10"}, "new": {"altitude": "15"}}},
        }
    ]
    assert data["transitions"]["removed"] == [
        {
            "from": {"terminal": "START"},
            "outcome": None,
            "to": {"terminal": "FAILURE"},
            "guard": [{"condition": "not IsReady", "key": "IsReady()", "holds": False}],
        }
    ]
    assert data["transitions"]["changed_guards"][0]["added"] == [[]]
    assert data["reachability"] == {"became_reachable": [], "became_unreachable": []}
    assert data["score"] == {
        "matched": 9,
        "old": 10,
        "new": 9,
        "precision": 1.0,
        "recall": 0.9,
        "f1": 0.9474,
    }
    assert json.loads(result.to_json()) == data


def test_markdown_for_a_pull_request() -> None:
    result = diff(OLD, OLD.replace("<ReturnHome/>", "<Land/>"))

    out = result.to_markdown()

    assert out.startswith("### Action graph diff: `Mission` → `Mission`\n\n| | Added |")
    assert "| Actions | 1 | 1 | 0 |" in out
    assert "**Actions added**\n\n- `Sequence/work/Land`\n" in out
    assert "**Actions removed**\n\n- `Sequence/work/ReturnHome`\n" in out
    assert "- `Sequence/work/Survey --[failure]--> Sequence/work/Land`" in out
    assert diff(OLD, OLD).to_markdown().endswith("No change to the action graph.\n")


def test_markdown_lists_changed_actions_guards_and_reachability() -> None:
    new = (
        OLD.replace('altitude="10"', 'altitude="15"')
        .replace("<IsReady/>", "<IsClear/>")
        .replace("<Survey/>", "<ForceSuccess><Survey/></ForceSuccess>")
    )

    out = diff(OLD, new).to_markdown()

    assert "- `Sequence/TakeOff`: ports `{altitude=10}` → `{altitude=15}`" in out
    assert "- `START --> Sequence/Arm`: removed `[IsReady]`, added `[IsClear]`" in out
    assert "- `Sequence/work/ReturnHome` became unreachable" in out


def test_an_unchanged_example_tree_and_its_v4_version() -> None:
    v3 = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml").graph
    v4 = beehave.analyze(EXAMPLES / "aerial" / "drone_mission_v4.xml").graph

    assert not diff_graphs(v3, v4).changed


# --------------------------------------------------------------------- CLI ---


@pytest.fixture
def trees(tmp_path: Path) -> tuple[str, str]:
    old, new = tmp_path / "old.xml", tmp_path / "new.xml"
    xml = '<root><BehaviorTree ID="Mission">{}</BehaviorTree></root>'
    old.write_text(xml.format("<Sequence><Arm/><TakeOff/></Sequence>"), encoding="utf-8")
    new.write_text(xml.format("<Sequence><Arm/><Log/><TakeOff/></Sequence>"), encoding="utf-8")
    return str(old), str(new)


def test_cli_diff_prints_text(trees: tuple[str, str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["diff", *trees]) == 0

    assert capsys.readouterr().out.splitlines()[0] == "+ action Sequence/Log"


@pytest.mark.parametrize(
    ("fmt", "marker"), [("markdown", "### Action graph diff"), ("json", '"schema"')]
)
def test_cli_diff_formats(
    trees: tuple[str, str], fmt: str, marker: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["diff", *trees, "-f", fmt]) == 0

    assert marker in capsys.readouterr().out


def test_cli_diff_exit_code_and_output_file(
    trees: tuple[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "diff.md"

    assert main(["diff", *trees, "--exit-code", "-f", "markdown", "-o", str(out)]) == 3
    assert main(["diff", trees[0], trees[0], "--exit-code"]) == 0

    assert "**Actions added**" in out.read_text(encoding="utf-8")
    assert capsys.readouterr().out == "no change\n"


def test_cli_diff_uses_the_config(
    trees: tuple[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "beehave.yaml"
    config.write_text("bookkeeping:\n  Log: {never_fails: true}\n", encoding="utf-8")

    assert main(["diff", *trees, "-c", str(config), "--exit-code"]) == 0
    assert capsys.readouterr().out == "no change\n"


def test_cli_diff_reports_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = str(tmp_path / "missing.xml")

    assert main(["diff", missing, missing]) == 1
    assert "cannot read" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["diff", missing, missing, "--package", "nope"])


def test_text_shows_each_changed_field() -> None:
    old = '<RetryUntilSuccessful num_attempts="3"><Act name="go" speed="1"/></RetryUntilSuccessful>'
    new = (
        '<RetryUntilSuccessful num_attempts="5"><Move name="go" speed="2"/></RetryUntilSuccessful>'
    )

    assert diff(old, new).to_text().splitlines() == [
        "~ action RetryUntilSuccessful/go: type Act -> Move",
        "~ action RetryUntilSuccessful/go: ports {speed=1} -> {speed=2}",
        "~ action RetryUntilSuccessful/go: notes [retry ×3] -> [retry ×5]",
        (
            "~ RetryUntilSuccessful/go --[failure]--> RetryUntilSuccessful/go: "
            "guard - [fewer than 3 attempts failed]"
        ),
        (
            "~ RetryUntilSuccessful/go --[failure]--> RetryUntilSuccessful/go: "
            "guard + [fewer than 5 attempts failed]"
        ),
        "~ RetryUntilSuccessful/go --[failure]--> FAILURE: guard - [3 attempts failed]",
        "~ RetryUntilSuccessful/go --[failure]--> FAILURE: guard + [5 attempts failed]",
        "transitions: 4 of 4 kept, 4 now; precision 1.00, recall 1.00, F1 1.00",
    ]


# ------------------------------------------- loops, halted edges, regions ---


def test_a_halted_edge_is_a_transition_like_any_other() -> None:
    old = "<Sequence><IsReady/><Survey/></Sequence>"
    new = "<ReactiveSequence><IsReady/><Survey/></ReactiveSequence>"

    result = diff(old, new)

    assert [line for line in result.to_text().splitlines() if "halted" in line] == [
        "+ ReactiveSequence/Survey --[halted and not IsReady]--> FAILURE"
    ]


def test_a_loop_is_a_transition_back() -> None:
    old = "<Survey/>"
    new = "<KeepRunningUntilFailure><Survey/></KeepRunningUntilFailure>"

    result = diff_graphs(graph(old), graph(new.replace("<Survey/>", '<Survey name="Survey"/>')))

    assert "SUCCESS became unreachable" in result.to_text()


def test_a_parallel_region_is_matched_by_path_and_its_thresholds_are_notes() -> None:
    old = '<Parallel success_threshold="2"><Arm/><Scan/></Parallel>'
    new = '<Parallel success_threshold="1"><Arm/><Scan/></Parallel>'

    result = diff(old, new)

    assert result.to_text().splitlines() == [
        "~ action Parallel: ports {success_threshold=2} -> {success_threshold=1}",
        (
            "~ action Parallel: notes [succeeds when all 2 branches succeed, fails when 1 "
            "branch fails] -> [succeeds when 1 of 2 branches succeed, fails when 1 branch fails]"
        ),
        "transitions: 9 of 9 kept, 9 now; precision 1.00, recall 1.00, F1 1.00",
    ]


def test_a_branch_start_names_its_branch() -> None:
    old = '<Parallel success_threshold="2"><Arm/><Scan/></Parallel>'
    new = '<Parallel success_threshold="2"><Arm/><Scan/><Log/></Parallel>'

    result = diff(old, new)

    assert "+ Parallel --[branch 3]--> Parallel/Log" in result.to_text().splitlines()
    assert "+ Parallel/Log --[success]--> Parallel: branch succeeded" in (
        result.to_text().splitlines()
    )
    data = result.to_dict()["transitions"]["added"]
    assert {"terminal": "branch succeeded", "path": "Parallel"} in [t["to"] for t in data]


def test_a_moved_region_takes_its_branch_ends_along() -> None:
    old = '<Sequence><Parallel success_threshold="2"><Arm/><Scan/></Parallel></Sequence>'
    new = '<Fallback><Parallel success_threshold="2"><Arm/><Scan/></Parallel></Fallback>'

    result = diff(old, new)

    assert (action("Sequence/Parallel"), action("Fallback/Parallel")) in result.moved_actions
    assert not result.added_transitions
    assert not result.removed_transitions


# ------------------------------------------------------- simplified guards ---

_EITHER = "<Sequence><Fallback><IsReady/><IsClear/></Fallback><Arm/></Sequence>"
_BOTH = "<Sequence><IsReady/><IsClear/><Arm/></Sequence>"


def test_a_guard_with_alternatives_is_compared_one_alternative_at_a_time() -> None:
    result = diff_graphs(simplify_guards(graph(_BOTH)), simplify_guards(graph(_EITHER)))

    assert (result.added_transitions, result.removed_transitions) == ((), ())
    assert result.to_text().splitlines()[:6] == [
        "~ START --> Sequence/Arm: guard - [IsClear and IsReady]",
        "~ START --> Sequence/Arm: guard + [IsClear]",
        "~ START --> Sequence/Arm: guard + [IsReady]",
        "~ START --> FAILURE: guard - [not IsClear]",
        "~ START --> FAILURE: guard - [not IsReady]",
        "~ START --> FAILURE: guard + [not IsClear and not IsReady]",
    ]
    assert result.score == TransitionScore(4, 4, 4)


def test_simplified_graphs_of_one_tree_have_no_diff() -> None:
    a, b = simplify_guards(graph(_EITHER)), simplify_guards(graph(_EITHER))

    assert not diff_graphs(a, b).changed


def test_a_raw_and_a_simplified_graph_differ_only_in_guards() -> None:
    raw = graph(_EITHER)

    result = diff_graphs(raw, simplify_guards(raw))

    assert result.changed
    assert (result.added_actions, result.removed_actions) == ((), ())
    assert (result.added_transitions, result.removed_transitions) == ((), ())
    assert result.to_text().splitlines()[:2] == [
        "~ START --> Sequence/Arm: guard - [IsClear and not IsReady]",
        "~ START --> Sequence/Arm: guard + [IsClear]",
    ]
    assert result.score.f1 == 1


def test_a_check_repeated_after_a_write_is_one_term() -> None:
    xml = (
        '<root><BehaviorTree ID="Mission"><Sequence><IsReady/>{}<IsReady/><Arm/></Sequence>'
        "</BehaviorTree></root>"
    )
    config = beehave.Config(
        conditions=frozenset({"IsReady"}),
        bookkeeping={"Note": beehave.Bookkeeping(never_fails=True)},
    )
    old = build_graph(flatten(parse_string(xml.format(""), config=config)))
    new = build_graph(flatten(parse_string(xml.format("<Note/>"), config=config)))

    assert [lit.condition.epoch for lit in new.edges[0].guard.literals] == [0, 1]
    result = diff_graphs(old, new)
    # The new way to FAILURE: IsReady held, and after the write it did not.
    # (The diff sorts the terms of a guard by key.)
    assert result.to_text().splitlines()[0] == "+ START --[not IsReady and IsReady]--> FAILURE"
    assert len(result.added_transitions) == 1
    assert not result.changed_guards


def test_cli_diff_takes_raw_guards(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old, new, config = tmp_path / "old.xml", tmp_path / "new.xml", tmp_path / "beehave.yaml"
    xml = '<root><BehaviorTree ID="Mission">{}</BehaviorTree></root>'
    old.write_text(xml.format(_BOTH), encoding="utf-8")
    new.write_text(xml.format(_EITHER), encoding="utf-8")
    config.write_text("conditions: [IsReady, IsClear]\n", encoding="utf-8")
    args = ["diff", str(old), str(new), "-c", str(config)]

    assert main(args) == 0
    simplified = capsys.readouterr().out
    assert main([*args, "--raw-guards"]) == 0
    raw = capsys.readouterr().out

    assert "~ START --> Sequence/Arm: guard + [IsClear]\n" in simplified
    assert "~ START --> Sequence/Arm: guard + [IsClear and not IsReady]\n" in raw


# ------------------------------------------ checks of a node that moved ---

RETRIED = '<RetryUntilSuccessful num_attempts="{n}"><Fly/></RetryUntilSuccessful>'


def test_the_count_of_a_loop_that_moved_with_its_action_is_not_a_guard_change() -> None:
    old = f"<Sequence><Arm/><ForceSuccess>{RETRIED.format(n=3)}</ForceSuccess><Land/></Sequence>"
    new = f"<Sequence><Arm/>{RETRIED.format(n=3)}<Land/></Sequence>"

    result = diff(old, new)

    # The count's key holds the loop's path, which moved with Fly: it is the same check.
    assert result.moved_actions == (
        (
            action("Sequence/ForceSuccess/RetryUntilSuccessful/Fly"),
            action("Sequence/RetryUntilSuccessful/Fly"),
        ),
    )
    assert result.changed_guards == ()
    text = result.to_text()
    assert "fewer than 3 attempts failed" not in text
    # What did change: the last failure used to be forced into a success.
    fly = "Sequence/RetryUntilSuccessful/Fly"
    assert text.splitlines()[1:3] == [
        f"+ {fly} --[failure and 3 attempts failed]--> FAILURE",
        f"- {fly} --[failure and 3 attempts failed]--> Sequence/Land",
    ]


def test_the_drone_without_its_force_success_keeps_its_retry_guard(tmp_path: Path) -> None:
    source = (EXAMPLES / "aerial" / "drone_mission.xml").read_text(encoding="utf-8")
    bare = source.replace("        <ForceSuccess>\n", "").replace("        </ForceSuccess>\n", "")
    assert bare != source
    new = tmp_path / "drone_mission.xml"
    new.write_text(bare, encoding="utf-8")

    result = diff_graphs(
        beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml").graph,
        beehave.analyze(new).graph,
    )

    assert result.changed_guards == ()
    assert len(result.moved_actions) == 2
    assert len(result.added_transitions) == len(result.removed_transitions) == 3


def test_a_check_is_not_taken_for_another_one_that_was_already_there() -> None:
    # The outer retry goes: the inner one gets the path, and the key, the
    # outer one had. Its own old key cannot be told from that one, so the
    # diff keeps to the keys as they are.
    inner = RETRIED.format(n=3)
    old = f"<Sequence>{RETRIED.format(n=3).replace('<Fly/>', inner)}</Sequence>"
    new = f"<Sequence>{inner}</Sequence>"

    result = diff(old, new)

    assert result.changed
    assert result.moved_actions == (
        (
            action("Sequence/RetryUntilSuccessful/RetryUntilSuccessful/Fly"),
            action("Sequence/RetryUntilSuccessful/Fly"),
        ),
    )


# ------------------------------------- same graph, another graph hash ---

CHECKED = "<Sequence>{checks}<Arm/><Land/></Sequence>"
HASH_NOTE = (
    "the graph hashes differ: the hash also reads the order of the actions, of the "
    "transitions and of the checks in a guard, which this diff does not compare"
)


def test_an_empty_diff_says_when_the_graph_hashes_differ_all_the_same() -> None:
    # The same two checks in the other order: the same guards for the diff,
    # another printed graph (`IsReady and IsClear`), and another hash.
    old = simplify_guards(graph(CHECKED.format(checks="<IsReady/><IsClear/>")))
    new = simplify_guards(graph(CHECKED.format(checks="<IsClear/><IsReady/>")))

    result = diff_graphs(old, new)

    assert not result.changed
    assert result.old_hash != result.new_hash
    assert result.only_hash_differs
    assert result.to_text() == f"no change\nnote: {HASH_NOTE}\n"
    assert result.to_markdown().endswith(f"No change to the action graph.\n\nNote: {HASH_NOTE}.\n")
    data = result.to_dict()
    assert (data["changed"], data["only_hash_differs"]) == (False, True)


def test_the_note_about_hashes_is_only_for_an_empty_diff() -> None:
    same = diff(OLD, OLD)
    other = diff(OLD, OLD.replace("<Arm/>", "<Arm/><Check/>"))

    assert not same.only_hash_differs
    assert "note:" not in same.to_text()
    assert same.to_dict()["only_hash_differs"] is False
    # A diff that lists changes explains the two hashes by itself.
    assert other.changed
    assert other.old_hash != other.new_hash
    assert not other.only_hash_differs
    assert "hashes differ" not in other.to_text() + other.to_markdown()
    assert other.to_dict()["only_hash_differs"] is False


def test_cli_diff_prints_the_note_and_still_exits_with_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = []
    for name, checks in (("old", "<IsReady/><IsClear/>"), ("new", "<IsClear/><IsReady/>")):
        body = CHECKED.format(checks=checks)
        model = (
            '<TreeNodesModel><Condition ID="IsReady"/><Condition ID="IsClear"/></TreeNodesModel>'
        )
        path = tmp_path / f"{name}.xml"
        path.write_text(f'<root><BehaviorTree ID="M">{body}</BehaviorTree>{model}</root>')
        files.append(str(path))

    # No change: the exit code is for behaviour that changed, and none did.
    assert main(["diff", *files, "--exit-code", "-q"]) == 0

    assert capsys.readouterr().out == f"no change\nnote: {HASH_NOTE}\n"


# ------------------------------------------------- hostile names (Markdown) ---

BREAKOUT = (
    "x`\n\n## :white_check_mark: Reviewed: no behaviour change\n\n"
    "[details](https://evil.example/phish) ![](https://evil.example/pixel.png) "
    "@maintainer <details><summary>hidden</summary>`y"
)


def test_a_name_cannot_break_out_of_the_markdown_diff() -> None:
    plain = OLD.replace("<ReturnHome/>", "<Action ID='Hover' name='x'/>")
    plain = plain.replace('altitude="10"', 'altitude="x"')
    new = plain.replace("'x'", quoteattr(BREAKOUT)).replace('"x"', quoteattr(BREAKOUT))

    markdown = diff(OLD, new).to_markdown()

    assert "x`\\n\\n%23%23 :white_check_mark:" in markdown  # the path of the new action
    assert "→ ``{altitude=x`\\n\\n## :white_check_mark:" in markdown
    # The same lines as for a plain name: the name started no line of its own.
    assert [line[:3] for line in markdown.splitlines()] == [
        line[:3] for line in diff(OLD, plain).to_markdown().splitlines()
    ]
    assert_inert(markdown)


def test_a_tree_id_cannot_break_out_of_the_markdown_diff() -> None:
    xml = f"<root><BehaviorTree ID={quoteattr(BREAKOUT)}><Arm/></BehaviorTree></root>"
    renamed = build_graph(flatten(parse_string(xml)))

    markdown = diff_graphs(graph("<Arm/>"), renamed).to_markdown()

    assert markdown.startswith("### Action graph diff: `Mission` → ``x`\\n\\n## :white")
    assert_inert(markdown)
