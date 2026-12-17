"""Project configuration file."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from beehave.config import Bookkeeping, Config, config_from_dict, find_config, load_config
from beehave.diagnostics import Severity
from beehave.errors import ConfigError

if TYPE_CHECKING:
    from pathlib import Path


def test_load_lists(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text("conditions:\n  - BatteryOK\nactions: [Probe]\n")

    assert load_config(path) == Config(
        conditions=frozenset({"BatteryOK"}), actions=frozenset({"Probe"})
    )


def test_empty_file_is_an_empty_config(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text("")

    assert load_config(path) == Config()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([1, 2], "expected a mapping"),
        ({"condition": ["A"]}, "unknown key"),
        ({"conditions": "A"}, "must be a list"),
        ({"conditions": [1]}, "must be a list"),
        ({"conditions": ["A"], "actions": ["A"]}, "both a condition and an action: A"),
    ],
)
def test_invalid_configs(data: object, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        config_from_dict(data)


def test_invalid_yaml(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text("conditions: [\n")

    with pytest.raises(ConfigError, match="not valid YAML"):
        load_config(path)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "nope.yaml")


def test_find_config(tmp_path: Path) -> None:
    assert find_config(tmp_path) is None

    (tmp_path / ".beehave.yaml").write_text("")
    assert find_config(tmp_path) == tmp_path / ".beehave.yaml"

    (tmp_path / "beehave.yaml").write_text("")
    assert find_config(tmp_path) == tmp_path / "beehave.yaml"


def test_packages_are_relative_to_the_config_file(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text("packages:\n  my_robot_bt: src/bt\n  other: /opt/ros/share/other\n")

    packages = load_config(path).packages

    assert packages == {
        "my_robot_bt": tmp_path / "src" / "bt",
        "other": tmp_path / "/opt/ros/share/other",
    }


@pytest.mark.parametrize("value", [["a"], {"a": 1}, "a"])
def test_packages_must_map_names_to_directories(value: object) -> None:
    with pytest.raises(ConfigError, match="'packages' must map package names to directories"):
        config_from_dict({"packages": value})


def test_safety_actions_and_lint_rules(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text(
        "safety:\n"
        "  actions: [LandNow, EmergencyStop]\n"
        "lint:\n"
        "  masked-failure: off\n"  # YAML reads a bare off as false
        "  BH102: 'off'\n"
        "  fall-through: error\n"
        "  unhandled-failure: on\n"
        "  bh203: info\n"
    )

    config = load_config(path)

    assert config.safety == frozenset({"LandNow", "EmergencyStop"})
    assert config.lint == {
        "BH101": None,
        "BH102": None,
        "BH204": Severity.ERROR,
        "BH201": Severity.INFO,
        "BH203": Severity.INFO,
    }


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"safety": ["LandNow"]}, "'safety' must be a mapping with the key 'actions'"),
        ({"safety": {"action": ["LandNow"]}}, "'safety' must be a mapping"),
        ({"safety": {"actions": "LandNow"}}, "'safety.actions' must be a list"),
        ({"lint": ["fall-through"]}, "'lint' must map rule names to off, info, warning, error"),
        ({"lint": {"fall-thru": "off"}}, "lint: unknown rule 'fall-thru'; one of: masked-failure"),
        ({"lint": {7: "off"}}, "lint: unknown rule '7'"),
        ({"lint": {"fall-through": "fatal"}}, "fall-through must be off, on, info, warning, error"),
        ({"lint": {"fall-through": 2}}, "fall-through must be off, on, info, warning, error"),
    ],
)
def test_invalid_safety_and_lint_sections(data: object, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        config_from_dict(data)


def test_a_config_built_in_code_checks_its_lint_rules() -> None:
    with pytest.raises(ConfigError, match=r"unknown lint rule\(s\): BH999"):
        Config(lint={"BH999": None})


@pytest.mark.parametrize(
    ("sections", "problem"),
    [
        (
            {"conditions": ["IsLanded"]},
            "listed under conditions, so it is a check and not an action",
        ),
        ({"bookkeeping": ["IsLanded"]}, "listed under bookkeeping, so it is left out of the graph"),
        (
            {"nodes": {"IsLanded": "sequence"}},
            "listed under nodes, so it is a control or a decorator",
        ),
        (
            {"ontology": {"conditions": {"IsLanded": "landed"}}},
            "described under ontology.conditions; a safety action is an action",
        ),
    ],
)
def test_a_safety_action_the_other_sections_contradict(
    sections: dict[str, object], problem: str
) -> None:
    with pytest.raises(ConfigError) as error:
        config_from_dict({"safety": {"actions": ["LandNow", "IsLanded"]}, **sections})

    assert str(error.value) == f"safety.actions.IsLanded: IsLanded is {problem}"


def test_a_safety_action_can_be_an_action_with_an_ontology_entry() -> None:
    config = config_from_dict(
        {
            "actions": ["LandNow"],
            "safety": {"actions": ["LandNow"]},
            "ontology": {"actions": {"LandNow": {"label": "Emergency landing", "kind": "safety"}}},
        }
    )

    assert config.safety == frozenset({"LandNow"})
    assert config.ontology.actions["LandNow"].label == "Emergency landing"


def test_a_config_built_in_code_checks_its_safety_actions() -> None:
    with pytest.raises(ConfigError, match=r"safety\.actions\.Log: Log is listed under bookkeeping"):
        Config(safety=frozenset({"Log"}), bookkeeping={"Log": Bookkeeping()})


def test_an_ontology_and_the_lint_sections_load_from_one_file(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text(
        "ontology:\n"
        "  actions:\n"
        "    LandNow: Emergency landing\n"
        "safety:\n"
        "  actions: [LandNow]\n"
        "lint:\n"
        "  fall-through: error\n"
    )

    config = load_config(path)

    assert config.ontology.actions["LandNow"].label == "Emergency landing"
    assert config.safety == frozenset({"LandNow"})
    assert config.lint == {"BH204": Severity.ERROR}


def test_a_config_nested_too_deeply_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text("x: " + "[" * 600 + "]" * 600 + "\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="not a valid config: it is nested too deeply"):
        load_config(path)


def test_a_config_that_is_not_utf8_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_bytes(b"conditions: [\xff\xfe]\n")

    with pytest.raises(ConfigError, match=r"not a valid config: 'utf-8' codec can't decode"):
        load_config(path)


def test_a_number_too_long_for_yaml_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "beehave.yaml"
    path.write_text("lint: {x: " + "9" * 5000 + "}\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"beehave\.yaml"):
        load_config(path)
