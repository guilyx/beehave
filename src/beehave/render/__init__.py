"""Renderers turn an :class:`~beehave.graph.ActionGraph` into text.

- :func:`to_text`: one line per transition, for terminals and code review.
- :func:`to_mermaid`: a Mermaid flowchart, renders on GitHub and in docs.
- :func:`to_dot`: Graphviz DOT, for large graphs and image export.
- :func:`to_json`: a stable, versioned document for other tools (and the C2 view).
- :func:`to_html`: one self-contained page that draws the phase view and takes
  live status events.

Every renderer is deterministic: the same graph always gives the same bytes, so
outputs can be committed and diffed.

The text, Mermaid and DOT renderers take ``labels``: ``"node"`` (the default)
shows the names the tree uses, ``"operator"`` the labels of the project's
ontology. JSON always carries both.

They also take ``view``: ``"actions"`` (the default) is the action graph,
``"phases"`` the graph collapsed into the phase visits of the ontology
(:func:`beehave.phase_view`). JSON always carries both.
"""

from __future__ import annotations

from beehave.render._common import Labels, View
from beehave.render.dot import to_dot
from beehave.render.html import to_html
from beehave.render.json import to_json
from beehave.render.mermaid import to_mermaid
from beehave.render.text import to_text

FORMATS = {
    "text": to_text,
    "mermaid": to_mermaid,
    "dot": to_dot,
    "json": to_json,
    "html": to_html,
}

__all__ = ["FORMATS", "Labels", "View", "to_dot", "to_html", "to_json", "to_mermaid", "to_text"]
