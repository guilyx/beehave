"""The trees several test modules run on.

- The public trees under ``tests/fixtures/public/`` (BT.CPP examples, Groot
  test data, Nav2…), by name: byte-identical upstream files, see the README
  there.
- The py_trees demos.
- A few small trees with loops, reactive nodes and parallel regions.

A plain module: no test lives here.
"""

from __future__ import annotations

from typing import Any

from tests.helpers import FIXTURES

PUBLIC = FIXTURES / "public"
NAV2_MODELS = PUBLIC / "nav2" / "nav2_behavior_tree" / "nav2_tree_nodes.xml"
NAV2_JAZZY_MODELS = "v4/nav2-jazzy/nav2_behavior_tree/nav2_tree_nodes.xml"


# (name, tree file); trees that are only included by others are covered through them.
V3_TREES = [
    ("btcpp-subtree-test", "btcpp-v3/examples/test_files/subtree_test.xml"),
    ("btcpp-nested-includes", "btcpp-v3/tests/trees/parent_include_child_include_parent.xml"),
    ("groot-crossdoor", "groot/test_data/crossdoor_with_subtree.xml"),
    ("groot-show-all", "groot/test_data/show_all.xml"),
    ("groot-subtree-remapping", "groot/test_data/subtree_with_remapping.xml"),
    ("groot-key-reordering", "groot/test_data/test_xml_key_reordering_issue.xml"),
    ("nav2-follow-point", "nav2/nav2_bt_navigator/behavior_trees/follow_point.xml"),
    (
        "nav2-replanning-recovery",
        "nav2/nav2_bt_navigator/behavior_trees/navigate_to_pose_w_replanning_and_recovery.xml",
    ),
    (
        "nav2-goal-patience",
        (
            "nav2/nav2_bt_navigator/behavior_trees/"
            "navigate_to_pose_w_replanning_goal_patience_and_recovery.xml"
        ),
    ),
    (
        "nav2-replan-if-invalid",
        (
            "nav2/nav2_bt_navigator/behavior_trees/"
            "navigate_w_recovery_and_replanning_only_if_path_becomes_invalid.xml"
        ),
    ),
    ("nav2-odometry-calibration", "nav2/nav2_bt_navigator/behavior_trees/odometry_calibration.xml"),
]

NAV2_JAZZY_TREES = "v4/nav2-jazzy/nav2_bt_navigator/behavior_trees/"
_LITEBT = "v4/litebt/tests/LiteBT.Tests/DifferentialCorpus/"
_ORACLE = "v4/litebt/tools/btcpp-oracle/samples/"

# (name, files, tree); files are relative to the public fixtures folder.
V4_TREES: list[tuple[str, tuple[str, ...], str | None]] = [
    ("btcpp-check", ("v4/btcpp/examples/test_files/Check.xml",), None),
    ("btcpp-log-test", ("v4/btcpp/examples/test_files/log_test.xml",), "Main"),
    ("btcpp-subtree-test", ("v4/btcpp/examples/test_files/subtree_test.xml",), None),
    ("btcpp-talk", ("v4/btcpp/examples/test_files/subtrees/Talk.xml",), None),
    ("btcpp-corpus1", ("v4/btcpp/fuzzing/corpus/bt_corpus/corpus1.xml",), None),
    (
        "btcpp-nested-includes",
        ("v4/btcpp/tests/trees/parent_include_child_include_parent.xml",),
        None,
    ),
    (
        "btcpp-ros2-door-closed",
        ("v4/btcpp-ros2/btcpp_ros2_samples/behavior_trees/door_closed.xml",),
        None,
    ),
    (
        "btcpp-ros2-cross-door",
        (
            "v4/btcpp-ros2/btcpp_ros2_samples/behavior_trees/cross_door.xml",
            "v4/btcpp-ros2/btcpp_ros2_samples/behavior_trees/door_closed.xml",
        ),
        "CrossDoor",
    ),
    (
        "btcpp-ros2-sleep",
        ("v4/btcpp-ros2/btcpp_ros2_samples/behavior_trees/sleep_action.xml",),
        None,
    ),
    ("auto-apms-demo", ("v4/auto-apms/auto_apms_examples/behavior/demo.xml",), "HelloWorld"),
    (
        "auto-apms-skill-tree",
        ("v4/auto-apms/auto_apms_examples/behavior/simple_skill_tree.xml",),
        None,
    ),
    (
        "auto-apms-orchestrator",
        ("v4/auto-apms/auto_apms_mission/config/orchestrator_base.xml",),
        None,
    ),
    *(
        (f"litebt-{name}", (f"{_LITEBT}{name}.xml",), None)
        for name in (
            "a1-sequence",
            "a2-reactive",
            "a3-parallel",
            "a4-branch",
            "a5-decorator",
            "a6-script",
            "a7-precond-order",
            "b1-repeat",
            "b2-retry",
            "b3-subtree",
            "b4-runonce",
            "b5-subtree-local",
            "b6-halt",
            "b10-async-fallback",
            "b11-subtree-forward",
            "f1-ifthenelse-stale",
            "f2-whiledoelse-strand",
            "f3-entry-updated",
        )
    ),
    ("litebt-oracle-tier-a", (f"{_ORACLE}tier-a.xml",), None),
    ("litebt-oracle-tier-a-controls", (f"{_ORACLE}tier-a-controls.xml",), None),
    *(
        (f"nav2-jazzy-{name}", (f"{NAV2_JAZZY_TREES}{file}.xml", NAV2_JAZZY_MODELS), None)
        for name, file in (
            ("follow-point", "follow_point"),
            ("replanning-recovery", "navigate_to_pose_w_replanning_and_recovery"),
            ("goal-patience", "navigate_to_pose_w_replanning_goal_patience_and_recovery"),
            ("through-poses", "navigate_through_poses_w_replanning_and_recovery"),
            (
                "consistent-replanning",
                "nav_to_pose_with_consistent_replanning_and_if_path_becomes_invalid",
            ),
            ("odometry-calibration", "odometry_calibration"),
        )
    ),
    ("scan-n-plan", ("v4/scan-n-plan/snp_application/config/snp.xml",), "main"),
]

# v4 files paired with their v3 version, which must give the same graph.
V3_V4_PAIRS = [
    ("btcpp-v3/examples/test_files/Check.xml", "v4/btcpp/examples/test_files/Check.xml"),
    (
        "btcpp-v3/examples/test_files/subtrees/Talk.xml",
        "v4/btcpp/examples/test_files/subtrees/Talk.xml",
    ),
    (
        "btcpp-v3/examples/test_files/subtree_test.xml",
        "v4/btcpp/examples/test_files/subtree_test.xml",
    ),
    *(
        (f"btcpp-v3/tests/trees/{name}", f"v4/btcpp/tests/trees/{name}")
        for name in (
            "parent_include_child_include_parent.xml",
            "child/child_include_parent.xml",
            "parent_no_include.xml",
        )
    ),
]

# Files BT.CPP itself refuses to load.
INVALID_V4 = [
    ("v4/btcpp/fuzzing/corpus/bt_corpus/corpus3.xml", "subtree 'SubTree' is not defined"),
    ("v4/btcpp/fuzzing/corpus/bt_corpus/corpus4.xml", r"<ForceSuccess> needs exactly 1 child"),
]

# (name, factory, keyword arguments)
DEMOS: list[tuple[str, str, dict[str, Any]]] = [
    ("sequence", "py_trees.demos.sequence:create_root", {}),
    ("selector", "py_trees.demos.selector:create_root", {}),
    ("eternal-guard", "py_trees.demos.eternal_guard:create_root", {}),
    ("pick-up-where-you-left-off", "py_trees.demos.pick_up_where_you_left_off:create_root", {}),
    ("either-or", "py_trees.demos.either_or:create_root", {}),
    ("context-switching", "py_trees.demos.context_switching:create_root", {}),
    ("blackboard", "py_trees.demos.blackboard:create_root", {}),
    ("display-modes", "py_trees.demos.display_modes:create_root", {}),
    ("logging", "py_trees.demos.logging:create_tree", {}),
    ("stewardship", "py_trees.demos.stewardship:create_tree", {}),
    ("dot-graphs", "py_trees.demos.dot_graphs:create_tree", {"level": "all"}),
]

HARD_MODEL = (
    "<TreeNodesModel>"
    + "".join(f'<Condition ID="{name}"/>' for name in ("BatteryCritical", "Ready", "Seen"))
    + "</TreeNodesModel>"
)

HARD_TREES = {
    "failsafe-retry-region": (
        '<ReactiveFallback name="failsafe">'
        "<ReactiveSequence><BatteryCritical/><LandNow/></ReactiveSequence>"
        "<Sequence>"
        '<RetryUntilSuccessful num_attempts="3"><TakeOff/></RetryUntilSuccessful>'
        '<Parallel name="search" success_threshold="1" failure_threshold="2">'
        "<Scan/>"
        "<Sequence><Seen/><Track/></Sequence>"
        "</Parallel>"
        '<Timeout msec="100"><Land/></Timeout>'
        "</Sequence>"
        "</ReactiveFallback>"
    ),
    "nested-regions": (
        '<Parallel name="outer" success_threshold="2" failure_threshold="1">'
        '<Parallel name="inner" success_threshold="2" failure_threshold="1">'
        "<Scan/><Track/></Parallel>"
        '<Repeat num_cycles="2"><Sequence><TakeOff/><Land/></Sequence></Repeat>'
        "</Parallel>"
    ),
    "loop-without-exit": (
        "<Sequence><TakeOff/>"
        '<KeepRunningUntilFailure><ReactiveSequence name="watch"><Ready/><Scan/>'
        "</ReactiveSequence></KeepRunningUntilFailure>"
        "<Land/></Sequence>"
    ),
    "memory-sequence-under-retry": (
        '<RetryUntilSuccessful num_attempts="-1">'
        "<SequenceStar><TakeOff/><Scan/><Land/></SequenceStar>"
        "</RetryUntilSuccessful>"
    ),
}
