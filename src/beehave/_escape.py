"""Make text from a tree, a config or a trace safe to write where it is read.

Names, labels, port values, file names and messages built from them come from
files other people wrote. Before one is written somewhere a character can act
(a terminal, a CI log, a comment of a diagram), :func:`visible` turns the
characters that act into text that shows them. JSON output does not need it:
JSON escapes them itself.

The Markdown reports are meant for pull-request comments, posted by a bot
under its own name. :func:`code_span` and :func:`markdown_text` write a name
and a sentence so that nothing in them is Markdown: no heading, link, image,
HTML or mention.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

# C0 and DEL, C1, and the two Unicode line separators that some log viewers
# and ``str.splitlines`` take for a line break.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_SHORT = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _shown(match: re.Match[str]) -> str:
    char = match.group()
    if char in _SHORT:
        return _SHORT[char]
    code = ord(char)
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def visible(text: str) -> str:
    r"""Return ``text`` with every control character written out, as ``\n`` or ``\x1b``.

    The result has no line break and no escape sequence: it stays on the line
    it is written on, and a terminal shows it instead of obeying it. Text
    without control characters is returned as it is.
    """
    return _CONTROL.sub(_shown, text)


def text_lines(lines: Iterable[str]) -> str:
    """Return lines of plain text, each on a line of its own whatever is in it.

    For text a person reads on a terminal or in a CI log. The only line
    breaks in the result are the ones between the lines given: a line break
    or an escape sequence inside a name is written out, so a name can neither
    start a line of its own (``::error ...`` is a command to a CI runner) nor
    drive the terminal.
    """
    return "".join(f"{visible(line)}\n" for line in lines)


def code_span(text: str) -> str:
    """Return ``text`` as a Markdown code span that nothing in it can end.

    CommonMark: a code span ends at a backtick string as long as the one that
    opened it, so the delimiter here is one backtick longer than any run in
    the text. A line break would let a block start (a heading, a list), so
    control characters are written out first. What is inside a code span is
    literal: no emphasis, link, image, HTML or autolink, and GitHub does not
    look for ``@mentions`` there.
    """
    text = visible(text)
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    # A space keeps a backtick at either end apart from the delimiter; a
    # renderer strips one space from each end when both ends have one.
    pad = " " if text[:1] in ("`", " ") or text[-1:] in ("`", " ") else ""
    return f"{fence}{pad}{text or ' '}{pad}{fence}"


# Characters that start or end something in a line of CommonMark or GFM:
# escapes, code spans, emphasis, strikethrough, links and images, HTML and
# autolinks in angle brackets, character references, table cells. An
# underscore between two letters or digits cannot open or close emphasis and
# is left alone, so snake_case names read as they are written.
_MARKUP = re.compile(r"[\\`*\[\]<&|~]|(?<![^\W_])_|_(?![^\W_])")
# What GitHub links without any markup, in text that is already rendered, so
# that no escape prevents it: mentions, e-mail addresses, bare URLs.
_LINKED = re.compile(r"@|://|www\.", re.IGNORECASE)


def markdown_text(text: str) -> str:
    """Return a sentence as Markdown text that reads as written and does nothing else.

    The sentence is ours, but the names in it are not. Markup characters are
    backslash-escaped. A word with ``@``, ``://`` or ``www.`` in it is written
    as a code span instead: GitHub turns mentions, addresses and bare URLs
    into links after the Markdown is rendered, where an escape no longer
    shows, and it leaves code alone. Control characters are written out, so
    the result is one line.
    """
    words = re.split("( +)", visible(text))
    return "".join(
        code_span(word) if _LINKED.search(word) else _MARKUP.sub(r"\\\g<0>", word) for word in words
    )


__all__ = ["code_span", "markdown_text", "text_lines", "visible"]
