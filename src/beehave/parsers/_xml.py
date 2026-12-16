"""A tiny, safe XML reader that keeps line numbers.

The standard library's ElementTree drops line numbers, and good error messages
need them. This reader builds a minimal element tree with expat directly and
refuses DTDs outright, so entity-expansion tricks cannot reach the parser.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from xml.parsers import expat

from beehave.errors import ParseError
from beehave.model import SourceLocation

MAX_DEPTH = 256
"""The most elements one inside the other. The deepest public tree in the test
corpus nests 14; the readers after this one go down a tree one call per level."""


@dataclass
class Element:
    """An XML element with the line it started on."""

    tag: str
    attrs: dict[str, str]
    line: int
    children: list[Element] = field(default_factory=list)


def read_xml(data: str | bytes, source: str | None) -> Element:
    """Parse ``data`` into an :class:`Element` tree.

    Args:
        data: The XML text.
        source: The file name, for error messages.

    Returns:
        The root element.

    Raises:
        ParseError: If the XML is not well-formed, declares a DOCTYPE, is in
            an encoding the parser does not read, or nests elements more than
            :data:`MAX_DEPTH` deep.
    """
    parser = expat.ParserCreate()
    stack: list[Element] = []
    roots: list[Element] = []

    def start(tag: str, attrs: dict[str, str]) -> None:
        element = Element(tag, attrs, parser.CurrentLineNumber)
        if len(stack) >= MAX_DEPTH:
            msg = f"elements are nested more than {MAX_DEPTH} deep"
            raise ParseError(msg, SourceLocation(source, element.line))
        (stack[-1].children if stack else roots).append(element)
        stack.append(element)

    def end(_tag: str) -> None:
        stack.pop()

    def doctype(*_args: object) -> None:
        location = SourceLocation(source, parser.CurrentLineNumber)
        msg = "DOCTYPE declarations are not allowed in tree files"
        raise ParseError(msg, location)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = doctype

    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        location = SourceLocation(source, exc.lineno)
        msg = f"not well-formed XML: {expat.errors.messages[exc.code]}"
        raise ParseError(msg, location) from exc
    except (ValueError, LookupError) as exc:
        # The encoding the file declares: one Python does not know (LookupError),
        # one expat cannot be given (multi-byte ones), or bytes that are not in it.
        msg = f"cannot read the XML in the encoding it declares: {exc}"
        raise ParseError(msg, SourceLocation(source, 1)) from exc
    return roots[0]
