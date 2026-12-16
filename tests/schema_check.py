"""A small JSON Schema checker for the tests.

Beehave has no JSON Schema dependency, and the test environment may not have
one either. This checks the keywords Beehave's own schemas use (draft-07), and
refuses a schema that uses any other, so the check cannot pass by ignoring a
rule. Where the ``jsonschema`` package is installed, the tests also run it.
"""

from __future__ import annotations

import copy
import re
from typing import Any

_ANNOTATIONS = frozenset({"$schema", "$id", "title", "description", "definitions"})
_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "null": (type(None),),
}


def strict(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a schema that refuses the fields it does not describe.

    The published schemas let unknown fields through, so documents of a newer
    Beehave stay valid. The tests use this copy, so a field the renderer
    writes cannot go undocumented.
    """
    result = copy.deepcopy(schema)

    def close(node: Any) -> None:
        if isinstance(node, dict):
            if "properties" in node and "required" in node:
                node.setdefault("additionalProperties", False)
            for value in node.values():
                close(value)
        elif isinstance(node, list):
            for value in node:
                close(value)

    close(result)
    return result


def errors(instance: Any, schema: dict[str, Any]) -> list[str]:
    """Return what is wrong with ``instance``, as ``path: message`` lines."""
    found: list[str] = []
    _check(instance, schema, schema, "$", found)
    return found


def _is(value: Any, name: str) -> bool:
    if name == "integer" and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[name])


def _check(
    value: Any, schema: dict[str, Any], root: dict[str, Any], at: str, out: list[str]
) -> None:
    for keyword, rule in schema.items():
        if keyword in _ANNOTATIONS or keyword == "then":
            continue
        if keyword == "$ref":
            target = root
            for part in rule.removeprefix("#/").split("/"):
                target = target[part]
            _check(value, target, root, at, out)
        elif keyword == "type":
            names = [rule] if isinstance(rule, str) else rule
            if not any(_is(value, name) for name in names):
                out.append(f"{at}: {value!r} is not of type {rule}")
        elif keyword == "const":
            if value != rule or type(value) is not type(rule):
                out.append(f"{at}: {value!r} is not {rule!r}")
        elif keyword == "enum":
            if value not in rule:
                out.append(f"{at}: {value!r} is not one of {rule}")
        elif keyword == "pattern":
            if isinstance(value, str) and not re.search(rule, value):
                out.append(f"{at}: {value!r} does not match {rule}")
        elif keyword in {"minimum", "minItems"}:
            out.extend(_too_small(keyword, value, rule, at))
        elif keyword == "required":
            if isinstance(value, dict):
                out.extend(f"{at}: '{name}' is missing" for name in rule if name not in value)
        elif keyword == "properties":
            if isinstance(value, dict):
                for name, sub in rule.items():
                    if name in value:
                        _check(value[name], sub, root, f"{at}.{name}", out)
        elif keyword == "additionalProperties":
            if isinstance(value, dict):
                for name in value.keys() - schema.get("properties", {}).keys():
                    if rule is False:
                        out.append(f"{at}: '{name}' is not in the schema")
                    elif rule is not True:
                        _check(value[name], rule, root, f"{at}.{name}", out)
        elif keyword == "items":
            if isinstance(value, list):
                for index, item in enumerate(value):
                    _check(item, rule, root, f"{at}[{index}]", out)
        elif keyword == "oneOf":
            matches = sum(not errors_of(value, sub, root) for sub in rule)
            if matches != 1:
                out.append(f"{at}: matches {matches} of the {len(rule)} alternatives, not 1")
        elif keyword == "if":
            if not errors_of(value, rule, root) and "then" in schema:
                _check(value, schema["then"], root, at, out)
        else:
            msg = f"tests/schema_check.py does not know the keyword '{keyword}'"
            raise NotImplementedError(msg)


def _too_small(keyword: str, value: Any, least: int, at: str) -> list[str]:
    if keyword == "minimum" and _is(value, "integer") and value < least:
        return [f"{at}: {value} is less than {least}"]
    if keyword == "minItems" and isinstance(value, list) and len(value) < least:
        return [f"{at}: has {len(value)} items, fewer than {least}"]
    return []


def errors_of(value: Any, schema: dict[str, Any], root: dict[str, Any]) -> list[str]:
    """Return what is wrong with ``value`` against one part of a schema."""
    found: list[str] = []
    _check(value, schema, root, "$", found)
    return found
