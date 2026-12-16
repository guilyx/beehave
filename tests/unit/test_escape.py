"""Writing names from a tree where a character can act: terminals, comments, Markdown."""

from __future__ import annotations

import re

import pytest

from beehave._escape import code_span, markdown_text, visible


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Arm", "Arm"),
        ("a\nb", "a\\nb"),
        ("a\r\nb\tc", "a\\r\\nb\\tc"),
        ("\x1b]0;title\x07\x1b[2K", "\\x1b]0;title\\x07\\x1b[2K"),
        ("\x9b31m", "\\x9b31m"),
        ("\x7f\x00\x85", "\\x7f\\x00\\x85"),
        ("a\u2028b\u2029c", "a\\u2028b\\u2029c"),
        ("Décollage ✓ 離陸", "Décollage ✓ 離陸"),
    ],
)
def test_control_characters_are_written_out(text: str, shown: str) -> None:
    assert visible(text) == shown
    assert len(visible(text).splitlines()) <= 1


@pytest.mark.parametrize(
    ("text", "span"),
    [
        ("Arm", "`Arm`"),
        ("a`b", "``a`b``"),
        ("a``b`c", "```a``b`c```"),
        ("`x`", "`` `x` ``"),
        ("x`", "`` x` ``"),
        (" x ", "`  x  `"),
        ("", "` `"),
        ("a\n\n## heading", "`a\\n\\n## heading`"),
        ("<b>@user [x](y)", "`<b>@user [x](y)`"),
    ],
)
def test_a_code_span_cannot_be_ended_by_what_is_in_it(text: str, span: str) -> None:
    assert code_span(text) == span


def test_a_code_span_delimiter_is_longer_than_any_run_of_backticks_inside() -> None:
    for runs in range(1, 6):
        span = code_span("x" + "`" * runs + "y")

        assert span.startswith("`" * (runs + 1) + "x")
        assert span.endswith("y" + "`" * (runs + 1))


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("when LandNow fails, Arm runs next", "when LandNow fails, Arm runs next"),
        (
            "1 of 2 actions: compute_path, Arm#2 (x > 1)",
            "1 of 2 actions: compute_path, Arm#2 (x > 1)",
        ),
        ("a *b* _c_ __d__ ~~e~~", "a \\*b\\* \\_c\\_ \\_\\_d\\_\\_ \\~\\~e\\~\\~"),
        ("x`y", "x\\`y"),
        ("[details](http:evil) ![](p.png)", "\\[details\\](http:evil) !\\[\\](p.png)"),
        ("<details><summary>", "\\<details>\\<summary>"),
        ("&lt; &#64;", "\\&lt; \\&#64;"),
        ("a\\*b", "a\\\\\\*b"),
        ("a\n\n## Reviewed", "a\\\\n\\\\n## Reviewed"),  # renders as a\n\n## Reviewed
        ("ping @maintainer now", "ping `@maintainer` now"),
        ("see https://evil.example/x.", "see `https://evil.example/x.`"),
        ("see (www.evil.example)", "see `(www.evil.example)`"),
        ("mail a@b.example", "mail `a@b.example`"),
        ("[x](https://evil.example/`)", "``[x](https://evil.example/`)``"),
    ],
)
def test_a_sentence_is_written_so_that_nothing_in_it_is_markdown(text: str, written: str) -> None:
    assert markdown_text(text) == written


def outside_code_spans(line: str) -> str:
    """Return what CommonMark reads as text in ``line``: everything but its code spans.

    A backslash escape is read first, so an escaped backtick opens nothing.
    """
    out, position = [], 0
    token = re.compile(r"\\.|`+")
    while (opening := token.search(line, position)) is not None:
        closing = None
        if opening.group().startswith("`"):
            closing = re.compile(rf"(?<!`){opening.group()}(?!`)").search(line, opening.end())
        if closing is None:  # an escape, or a backtick string without its pair: literal
            out.append(line[position : opening.end()])
            position = opening.end()
            continue
        out.append(line[position : opening.start()])
        position = closing.end()
    return "".join(out) + line[position:]


def assert_inert(markdown: str) -> None:
    """Nothing a tree wrote is Markdown: no block starts, and markers only occur in code."""
    for line in markdown.splitlines():
        assert not line.startswith("#") or line.startswith("### "), line  # our own title
        text = outside_code_spans(line).replace("](https://guilyx.github.io/beehave/", "")
        text = re.sub(r"\\[\\`*_\[\]<&|~]", "", text)  # escaped: literal characters
        for marker in ("](", "@", "<", "://", "[", "`", "*", "&"):
            assert marker not in text.replace("**", "", 2).replace("[", "", 1), line


def test_the_test_helper_reads_code_spans_like_commonmark() -> None:
    assert outside_code_spans("a `b` c ``d`e`` f") == "a  c  f"
    assert outside_code_spans("a `b`` c` d") == "a  d"
    assert outside_code_spans("a ``b` c") == "a ``b` c"
    assert outside_code_spans("a \\` `b` \\` c") == "a \\`  \\` c"
