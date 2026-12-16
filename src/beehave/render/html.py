"""HTML rendering: one self-contained page that draws the phase view.

The page embeds the JSON document of :func:`beehave.to_json` and a small
script that draws it. There is no build step, no framework and no network
request: the file can be opened from disk, attached to a report or put in an
``<iframe>`` of a ground-control UI, which then drives it with status events
(``window.beehaveViewer.setStatus({action: "a4", status: "running"})``).

A tree's strings are untrusted. They only enter the page inside the embedded
JSON, escaped so that no string can end the data block, and the script writes
them as text, never as markup. A content security policy in the page allows
exactly its own style sheet and script, and nothing from the network.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from html import escape
from importlib.resources import files
from typing import TYPE_CHECKING

from beehave.phases import require_phase_view
from beehave.render._common import Labels, View
from beehave.render.json import to_dict

if TYPE_CHECKING:
    from beehave.graph import ActionGraph

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
# Inside a <script> block these could end the block or start a comment; U+2028
# and U+2029 end a line in older JavaScript. JSON reads the escapes back.
_UNSAFE = {
    "<": "\\u003c",
    ">": "\\u003e",
    "&": "\\u0026",
    chr(0x2028): "\\u2028",
    chr(0x2029): "\\u2029",
}


def to_html(
    graph: ActionGraph, *, labels: Labels | str = Labels.OPERATOR, view: View | str = View.PHASES
) -> str:
    """Render the graph as a self-contained HTML page that draws its phase view.

    Args:
        graph: The action graph, annotated by an ontology that gives phases.
        labels: The names the page shows first: ``"operator"`` (the default
            here) or ``"node"``. The page has a button to switch.
        view: Accepted so every renderer can be called the same way. The page
            always starts from the phase view and opens phases into actions.

    Raises:
        beehave.BeehaveError: If no action has a phase.
    """
    View(view)
    require_phase_view(graph)
    css = _asset("viewer.css")
    script = _asset("viewer.js")
    values = {
        "title": escape(f"{graph.tree} · Beehave phase view"),
        "labels": Labels(labels).value,
        "css": css,
        "css_hash": _csp_hash(css),
        "js": script,
        "js_hash": _csp_hash(script),
        "data": embed_json(to_dict(graph)),
    }
    # One pass: a value is never searched for placeholders.
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], _asset("template.html"))


def embed_json(data: object) -> str:
    r"""Return JSON text that is safe inside an HTML ``<script>`` block.

    ``<``, ``>`` and ``&`` are written as ``\uXXXX`` escapes, so no string of
    the data can close the block (``</script>``) or open a comment. The text
    is still JSON: ``JSON.parse`` gives the same data back.
    """
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return "".join(_UNSAFE.get(char, char) for char in text)


def _asset(name: str) -> str:
    return (files("beehave") / "viewer" / name).read_text(encoding="utf-8")


def _csp_hash(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")
