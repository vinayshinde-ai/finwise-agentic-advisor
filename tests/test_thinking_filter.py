"""Tests for the streaming <thinking> block filter in request_factory.

Validates: Requirements 4.6
"""
import asyncio
import re
from unittest.mock import MagicMock, patch

from hypothesis import given, strategies as st

from request_factory import _ThinkingFilter, create_request_context


def run_filter(chunks):
    f = _ThinkingFilter()
    return "".join(f.feed(c) for c in chunks) + f.flush()


def reference(text):
    return re.sub(
        r"<thinking>.*?(?:</thinking>\s*|\Z)", "", text, flags=re.I | re.S
    )


class TestThinkingFilterUnit:
    def test_single_block(self):
        assert run_filter(["<thinking>plan</thinking>Answer"]) == "Answer"

    def test_split_at_every_boundary(self):
        text = "Hi <thinking>reason x</thinking>\n\nAnswer < 5"
        expected = "Hi Answer < 5"
        for i in range(len(text) + 1):
            assert run_filter([text[:i], text[i:]]) == expected
        assert run_filter(list(text)) == expected

    def test_multiple_blocks(self):
        text = "<thinking>a</thinking>One <thinking>b</thinking> Two"
        assert run_filter([text]) == "One Two"

    def test_no_block(self):
        assert run_filter(["plain ", "text"]) == "plain text"

    def test_unclosed_block_dropped(self):
        assert run_filter(["Before <thinking>never ", "closed </think"]) == "Before "

    def test_mixed_case(self):
        assert run_filter(["<ThInKiNg>x</THINKING>ok"]) == "ok"

    def test_lone_angle_bracket_passes_through(self):
        assert run_filter(["x ", "<", " 5"]) == "x < 5"
        assert run_filter(["a <thin"]) == "a <thin"

    def test_leading_whitespace_after_block_stripped_across_chunks(self):
        assert run_filter(["<thinking>x</thinking>", "\n ", "\nAnswer"]) == "Answer"

    def test_text_streams_promptly(self):
        f = _ThinkingFilter()
        assert f.feed("hello world") == "hello world"


_pieces = st.one_of(
    st.text(alphabet="ab <>/\nthinkgTHINKG5", max_size=12),
    st.builds(
        lambda body, close: "<thinking>" + body + ("</thinking>" if close else ""),
        st.text(alphabet="xy <\n", max_size=10),
        st.booleans(),
    ),
)


@given(
    pieces=st.lists(_pieces, max_size=6),
    cuts=st.lists(st.integers(min_value=0, max_value=100), max_size=8),
)
def test_property_chunked_output_matches_regex_reference(pieces, cuts):
    """**Validates: Requirements 4.6**"""
    text = "".join(pieces)
    points = sorted({c % (len(text) + 1) for c in cuts} | {0, len(text)})
    chunks = [text[a:b] for a, b in zip(points, points[1:])]
    assert run_filter(chunks) == reference(text)


class TestCreateRequestContextFiltering:
    @patch("request_factory._store_memory_event")
    @patch("request_factory._create_per_request_agent")
    @patch("request_factory._query_memory")
    def test_yields_no_thinking_and_stores_filtered(
        self, mock_query, mock_create, mock_store
    ):
        mock_query.return_value = None
        parts = ["<thin", "king>use kb tool</thi", "nking>\n", "A deduct", "ible is X."]

        async def mock_stream(*args, **kwargs):
            for p in parts:
                yield {"data": p}
            yield {"other": 1}

        agent = MagicMock()
        agent.stream_async = mock_stream
        mock_create.return_value = agent

        async def run():
            return [c async for c in create_request_context("q", "u", "s", "mem-1")]

        chunks = asyncio.run(run())
        joined = "".join(chunks)
        assert joined == "A deductible is X."
        assert "thinking" not in joined.lower()
        mock_store.assert_called_once_with("mem-1", "u", "s", "q", "A deductible is X.")
