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
not know. Removing, renaming or redefining a field, or a new value in a
closed list, gives a new version and a new file, next to the old one.

Every published schema stays shipped: version 3 is what this Beehave writes
(:data:`SCHEMAS`), and version 2, written by Beehave 0.5 to 0.10, is still
there for the documents those releases wrote (``json_schema(version=2)``).
Version 2 gained fields on the way (``operator`` and ``operator_label`` in
0.7, ``phase_view`` and ``text`` in 0.8); its schema has them as optional, so
it accepts a document of any of those releases.
Version 1 of the action graph (a guard as one flat list of terms) was never
published as a schema, so there is no ``action-graph-1.json``.
"""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

from beehave.errors import BeehaveError

ACTION_GRAPH_VERSION = 3
"""The ``version`` of the ``beehave.action-graph`` documents this Beehave
writes. It is said here only: the renderer and :data:`SCHEMAS` read it."""

SCHEMA_VERSIONS = {"action-graph": {2: "action-graph-2.json", 3: "action-graph-3.json"}}
"""Every published schema file, by document name and document ``version``."""

SCHEMAS = {"action-graph": SCHEMA_VERSIONS["action-graph"][ACTION_GRAPH_VERSION]}
"""Schema file by document name, for the version this Beehave writes.
``action-graph`` is ``beehave graph -f json``."""


def schema_text(name: str = "action-graph", version: int | None = None) -> str:
    """Return a schema as the JSON text that is shipped and published.

    Args:
        name: The document name, a key of :data:`SCHEMAS`.
        version: The document ``version`` the schema describes. Default: the
            version this Beehave writes.

    Raises:
        beehave.BeehaveError: If there is no schema with this name, or none
            for this version.
    """
    try:
        filename = SCHEMAS[name]
    except KeyError:
        msg = f"no schema named '{name}'; there is: {', '.join(sorted(SCHEMAS))}"
        raise BeehaveError(msg) from None
    if version is not None:
        versions = SCHEMA_VERSIONS[name]
        if version not in versions:
            known = ", ".join(str(number) for number in sorted(versions))
            msg = f"no schema for version {version} of '{name}'; there is: {known}"
            raise BeehaveError(msg)
        filename = versions[version]
    return (files("beehave") / "schemas" / filename).read_text(encoding="utf-8")


def json_schema(name: str = "action-graph", version: int | None = None) -> dict[str, Any]:
    """Return a schema as Python data (JSON Schema, draft-07).

    Args:
        name: The document name, a key of :data:`SCHEMAS`.
        version: The document ``version`` the schema describes. Default: the
            version this Beehave writes.

    Raises:
        beehave.BeehaveError: If there is no schema with this name, or none
            for this version.

    Example:
        >>> import beehave
        >>> beehave.json_schema()["properties"]["schema"]["const"]
        'beehave.action-graph'
    """
    schema: dict[str, Any] = json.loads(schema_text(name, version))
    return schema


__all__ = ["ACTION_GRAPH_VERSION", "SCHEMAS", "SCHEMA_VERSIONS", "json_schema", "schema_text"]
