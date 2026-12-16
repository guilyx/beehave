"""The JSON Schemas of the documents Beehave writes.

The schemas are package data, so a tool can check a document without the
docs site::

    import beehave

    schema = beehave.json_schema()  # the action graph document, as a dict

Beehave never validates at run time: it has no JSON Schema dependency. The
tests validate every example against the schema.

Compatibility: the number in a schema's file name is the ``version`` of the
documents it describes. Within one version fields are only added, and the
schema lets unknown fields through, so a reader must ignore the fields it does
not know. Removing, renaming or redefining a field gives a new version and a
new file.

Only the schema of the version this Beehave writes is shipped. Version 1 of
the action graph (a guard as one flat list of terms) was never published as a
schema, so there is no ``action-graph-1.json``.
"""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

from beehave.errors import BeehaveError

SCHEMAS = {"action-graph": "action-graph-2.json"}
"""Schema file by document name. ``action-graph`` is ``beehave graph -f json``."""


def schema_text(name: str = "action-graph") -> str:
    """Return a schema as the JSON text that is shipped and published.

    Args:
        name: The document name, a key of :data:`SCHEMAS`.

    Raises:
        beehave.BeehaveError: If there is no schema with this name.
    """
    try:
        filename = SCHEMAS[name]
    except KeyError:
        msg = f"no schema named '{name}'; there is: {', '.join(sorted(SCHEMAS))}"
        raise BeehaveError(msg) from None
    return (files("beehave") / "schemas" / filename).read_text(encoding="utf-8")


def json_schema(name: str = "action-graph") -> dict[str, Any]:
    """Return a schema as Python data (JSON Schema, draft-07).

    Args:
        name: The document name, a key of :data:`SCHEMAS`.

    Raises:
        beehave.BeehaveError: If there is no schema with this name.

    Example:
        >>> import beehave
        >>> beehave.json_schema()["properties"]["schema"]["const"]
        'beehave.action-graph'
    """
    schema: dict[str, Any] = json.loads(schema_text(name))
    return schema


__all__ = ["SCHEMAS", "json_schema", "schema_text"]
