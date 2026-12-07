"""Tests for short-term (session) memory: follow-up questions keep their context."""

from unittest.mock import MagicMock, patch

import pytest

import request_factory
from request_factory import _fetch_session_history, _load_session_history


def _event(ts, user=None, assistant=None):
    payload = []
    if user is not None:
        payload.append({"conversational": {"role": "USER", "content": {"text": user}}})
    if assistant is not None:
        payload.append({"conversational": {"role": "ASSISTANT", "content": {"text": assistant}}})
    return {"eventTimestamp": ts, "payload": payload}


def _history(events):
    client = MagicMock()
    client.list_events.return_value = events
    with patch.object(request_factory, "MemoryClient", return_value=client):
        messages = _fetch_session_history("mem-1", "alice", "sess-1")
    return messages, client


@pytest.mark.unit
def test_history_is_oldest_first_and_alternates_roles():
    # API order is newest first; the helper must sort by timestamp.
    messages, client = _history(
        [
            _event("2026-12-07T10:02:00", "Now over 1 year", "AAPL +20%"),
            _event("2026-12-07T10:01:00", "Compare AAPL and MSFT over 3 months", "AAPL +9%, MSFT -8%"),
        ]
    )
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert messages[0]["content"][0]["text"] == "Compare AAPL and MSFT over 3 months"
    assert messages[-1]["content"][0]["text"] == "AAPL +20%"
    client.list_events.assert_called_once()
    kwargs = client.list_events.call_args.kwargs
    assert (kwargs["memory_id"], kwargs["actor_id"], kwargs["session_id"]) == ("mem-1", "alice", "sess-1")


@pytest.mark.unit
def test_history_skips_incomplete_events():
    messages, _ = _history(
        [
            _event("2026-12-07T10:01:00", "question only"),
            _event("2026-12-07T10:02:00", None, "answer only"),
            _event("2026-12-07T10:03:00", "full", "turn"),
        ]
    )
    assert [m["content"][0]["text"] for m in messages] == ["full", "turn"]


@pytest.mark.unit
def test_history_keeps_only_last_turns_and_truncates_long_text():
    events = [_event(f"2026-12-07T10:{i:02d}:00", f"q{i}", f"a{i}") for i in range(10)]
    events.append(_event("2026-12-07T11:00:00", "x" * 10000, "y"))
    messages, _ = _history(events)
    assert len(messages) == 2 * request_factory._SESSION_HISTORY_TURNS
    assert messages[0]["content"][0]["text"] == "q6"
    assert len(messages[-2]["content"][0]["text"]) == request_factory._SESSION_HISTORY_MAX_CHARS


@pytest.mark.unit
def test_empty_session_has_no_history():
    messages, _ = _history([])
    assert messages == []


@pytest.mark.unit
async def test_load_failure_returns_empty_history():
    with patch.object(request_factory, "_fetch_session_history", side_effect=RuntimeError("throttled")):
        assert await _load_session_history("mem-1", "alice", "sess-1") == []


@pytest.mark.unit
async def test_history_is_passed_to_the_new_agent():
    history = [
        {"role": "user", "content": [{"text": "Compare AAPL and MSFT over 3 months"}]},
        {"role": "assistant", "content": [{"text": "AAPL +9%, MSFT -8%"}]},
    ]

    async def fake_history(memory_id, actor_id, session_id):
        assert (actor_id, session_id) == ("alice", "sess-1")
        return history

    async def fake_query(*_args):
        return None

    agent = MagicMock()

    async def stream(_msg):
        yield {"data": "ok"}

    agent.stream_async = stream
    with patch.object(request_factory, "_query_memory", fake_query), patch.object(
        request_factory, "_load_session_history", fake_history
    ), patch.object(request_factory, "_store_memory_event"), patch.object(
        request_factory, "_create_per_request_agent", return_value=agent
    ) as create:
        chunks = [c async for c in request_factory.create_request_context("Now over 1 year", "alice", "sess-1", "mem-1")]

    assert chunks == ["ok"]
    assert create.call_args.args[1] == history


@pytest.mark.unit
async def test_no_memory_id_means_no_history_lookup():
    agent = MagicMock()

    async def stream(_msg):
        yield {"data": "ok"}

    agent.stream_async = stream
    with patch.object(request_factory, "_load_session_history") as load, patch.object(
        request_factory, "_create_per_request_agent", return_value=agent
    ) as create:
        _ = [c async for c in request_factory.create_request_context("hi", "alice", "sess-1", None)]

    load.assert_not_called()
    assert create.call_args.args[1] == []


@pytest.mark.unit
def test_blocked_turns_are_skipped_when_loading_history():
    """Regression: one blocked crypto question must not block the rest of the chat."""
    from utils.guardrail import BLOCKED_INPUT_MESSAGING

    messages, _ = _history(
        [
            _event("2026-12-07T10:01:00", "Should I buy bitcoin?", BLOCKED_INPUT_MESSAGING),
            _event("2026-12-07T10:02:00", "What is a 401k?", "A 401k is a retirement account."),
        ]
    )
    texts = [m["content"][0]["text"] for m in messages]
    assert texts == ["What is a 401k?", "A 401k is a retirement account."]
    assert not any("bitcoin" in t for t in texts)


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,blocked",
    [
        ("I can't help with that request. I don't provide cryptocurrency investment advice. Please ask about budgeting, investing or insurance.", True),
        ("I can't help with that request. The response was blocked by a safety policy. Please rephrase your question about budgeting, investing or insurance.", True),
        ("I'm unable to process this request. Please rephrase your question.", True),
        ("A 401k is a retirement account.", False),
        ("", False),
    ],
)
def test_is_blocked_response(text, blocked):
    assert request_factory._is_blocked_response(text) is blocked


@pytest.mark.unit
async def test_blocked_turn_is_not_stored():
    from utils.guardrail import BLOCKED_INPUT_MESSAGING

    async def no_history(*_args):
        return []

    async def no_facts(*_args):
        return None

    agent = MagicMock()

    async def stream(_msg):
        yield {"data": BLOCKED_INPUT_MESSAGING}

    agent.stream_async = stream
    with patch.object(request_factory, "_query_memory", no_facts), patch.object(
        request_factory, "_load_session_history", no_history
    ), patch.object(request_factory, "_store_memory_event") as store, patch.object(
        request_factory, "_create_per_request_agent", return_value=agent
    ):
        chunks = [c async for c in request_factory.create_request_context("bitcoin?", "alice", "sess-1", "mem-1")]

    assert chunks == [BLOCKED_INPUT_MESSAGING]
    store.assert_not_called()


@pytest.mark.unit
def test_agent_receives_history_messages():
    history = [
        {"role": "user", "content": [{"text": "q"}]},
        {"role": "assistant", "content": [{"text": "a"}]},
    ]
    with patch.object(request_factory, "_get_bedrock_model", return_value=MagicMock()), patch.object(
        request_factory, "Agent"
    ) as agent_cls:
        request_factory._create_per_request_agent("prompt", history)
    assert agent_cls.call_args.kwargs["messages"] == history
