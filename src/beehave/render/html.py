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
from urllib.parse import urlsplit

from beehave.phases import require_phase_view
from beehave.render._common import Labels, View
from beehave.render.json import to_dict

if TYPE_CHECKING:
    from beehave.graph import ActionGraph

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
_DEFAULT_PORTS = {"http": 80, "https": 443}
# A host name, an IPv4 address or (as urlsplit gives it, without brackets) an IPv6 one.
_HOST = re.compile(r"[a-z0-9.-]+|[0-9a-f:.]+")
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
    graph: ActionGraph,
    *,
    labels: Labels | str = Labels.OPERATOR,
    view: View | str = View.PHASES,
    allowed_origin: str | None = None,
) -> str:
    """Render the graph as a self-contained HTML page that draws its phase view.

    Args:
        graph: The action graph, annotated by an ontology that gives phases.
        labels: The names the page shows first: ``"operator"`` (the default
            here) or ``"node"``. The page has a button to switch.
        view: Accepted so every renderer can be called the same way. The page
            always starts from the phase view and opens phases into actions.
        allowed_origin: The origin of the page that will embed this one in an
            ``<iframe>`` and send it status events, such as
            ``"https://gcs.example"``. The page then takes ``postMessage``
            events from its parent window at that origin only, and tells only
            that origin that it is ready. ``None`` (the default) takes events
            from any window that holds a reference to the page.

    Raises:
        beehave.BeehaveError: If no action has a phase.
        ValueError: If ``allowed_origin`` is not an origin (see
            :func:`normalise_origin`).
    """
    View(view)
    require_phase_view(graph)
    origin = "" if allowed_origin is None else normalise_origin(allowed_origin)
    css = _asset("viewer.css")
    script = _asset("viewer.js")
    values = {
        "title": escape(f"{graph.tree} · Beehave phase view"),
        "labels": Labels(labels).value,
        "origin": f' data-allowed-origin="{escape(origin)}"' if origin else "",
        "css": css,
        "css_hash": _csp_hash(css),
        "js": script,
        "js_hash": _csp_hash(script),
        "data": embed_json(to_dict(graph)),
    }
    # One pass: a value is never searched for placeholders.
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], _asset("template.html"))


def normalise_origin(origin: str) -> str:
    """Return an origin the way a browser writes it in ``event.origin``.

    An origin is a scheme, a host and maybe a port, and nothing else:
    ``https://gcs.example`` or ``http://localhost:8080``. The scheme and the
    host are lower-cased and the default port of ``http`` and ``https`` is
    left out, because the viewer compares the text with what the browser
    reports.

    Raises:
        ValueError: If ``origin`` has a path, a query, a user name, no host,
            or is not a URL at all. ``*`` and ``null`` are not origins: the
            first would allow every window, the second every sandboxed or
            local page.
    """
    hint = "write it like https://gcs.example or http://localhost:8080"
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        parts, port = None, None
    if (
        parts is None
        or not parts.scheme
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path
        or parts.query
        or parts.fragment
        or origin != origin.strip()
        or not _HOST.fullmatch(parts.hostname)
        or parts.scheme == "file"  # a page opened from disk has no origin to name
    ):
        msg = f"{origin!r} is not an origin; {hint}"
        raise ValueError(msg)
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    default = _DEFAULT_PORTS.get(parts.scheme)
    return f"{parts.scheme}://{host}" + ("" if port in (None, default) else f":{port}")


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
