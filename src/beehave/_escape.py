"""Make text from a tree, a config or a trace safe to write where it is read.

Names, labels, port values, file names and messages built from them come from
files other people wrote. Before one is written somewhere a character can act
(a terminal, a CI log, a comment of a diagram), :func:`visible` turns the
characters that act into text that shows them. JSON output does not need it:
JSON escapes them itself.
"""

from __future__ import annotations

import re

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


__all__ = ["visible"]
