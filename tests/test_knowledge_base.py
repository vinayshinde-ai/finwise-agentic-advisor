"""Tests for knowledge_base.knowledge_base_tool (tasks 2.1-2.12).

All tests mock the bedrock-agent-runtime client; no AWS calls are made.
Property tests use the project's Hypothesis ``ci`` profile (100 examples) from conftest.py.
"""
from __future__ import annotations

import contextlib
import logging
import os
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import knowledge_base
from knowledge_base import (
    _FALLBACK_EMPTY_QUERY,
    _FALLBACK_ERROR,
    _FALLBACK_LOW_RELEVANCE,
    _FALLBACK_NOT_CONFIGURED,
    knowledge_base_tool,
)

KB_ID = "KB12345678"
THRESHOLD = 0.4  # documented default

PBT = settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def kb_env(client: MagicMock, **env: str):
    """Configure env vars and inject a mock retrieve client (works inside @given)."""
    values = {"KNOWLEDGE_BASE_ID": KB_ID}
    values.update(env)
    clear = [
        k
        for k in (
            "KNOWLEDGE_BASE_ID",
            "KNOWLEDGE_BASE_MAX_RESULTS",
            "KNOWLEDGE_BASE_RELEVANCE_THRESHOLD",
            "KNOWLEDGE_BASE_TIMEOUT_SECONDS",
        )
        if k not in values
    ]
    with patch.dict(os.environ, values):
        for k in clear:
            os.environ.pop(k, None)
        with patch.object(knowledge_base, "_get_client", return_value=client):
            yield client


def make_result(text: str, score: float, name: str) -> dict:
    return {
        "content": {"text": text},
        "score": score,
        "location": {"type": "S3", "s3Location": {"uri": f"s3://corpus-bucket/docs/{name}.md"}},
    }


def make_client(results: list[dict]) -> MagicMock:
    client = MagicMock()
    client.retrieve.return_value = {"retrievalResults": results}
    return client


def call(query: str, client: MagicMock, **env: str) -> str:
    with kb_env(client, **env):
        return knowledge_base_tool(query)


# Passage text avoids "Source:" and lowercase log words; names are unique per index.
passage_text = st.text(alphabet="QWJKVXZ ", min_size=8, max_size=60).filter(lambda s: s.strip())
good_score = st.floats(min_value=THRESHOLD, max_value=1.0, allow_nan=False)
low_score = st.floats(min_value=0.0, max_value=0.39, allow_nan=False)


def passages_strategy(score_strategy, min_size=1, max_size=20):
    return st.lists(st.tuples(passage_text, score_strategy), min_size=min_size, max_size=max_size)


def to_results(items) -> list[dict]:
    return [make_result(t, s, f"doc{i}") for i, (t, s) in enumerate(items)]


@pytest.fixture(autouse=True)
def reset_client_singleton():
    knowledge_base._bedrock_agent_runtime = None
    yield
    knowledge_base._bedrock_agent_runtime = None


# ---------------------------------------------------------------------------
# Property tests
# ---------------------------------------------------------------------------
@pytest.mark.property
@PBT
@given(query=st.text(min_size=1).filter(lambda s: s.strip()))
def test_property_1_nonempty_query_triggers_targeted_retrieve(query):
    """Feature: knowledge-base, Property 1. **Validates: Requirements 1.2**"""
    client = make_client([make_result("QQQQQQQQ", 0.9, "a")])
    created = MagicMock(return_value=client)
    # Use the real client factory path so the region is exercised; boto3 itself is mocked.
    with patch.dict(os.environ, {"KNOWLEDGE_BASE_ID": KB_ID}), patch("config.boto3.client", created):
        knowledge_base._bedrock_agent_runtime = None
        knowledge_base_tool(query)
    client.retrieve.assert_called_once()
    kwargs = client.retrieve.call_args.kwargs
    assert kwargs["knowledgeBaseId"] == KB_ID
    assert kwargs["retrievalQuery"] == {"text": query}
    assert created.call_args.args[0] == "bedrock-agent-runtime"
    assert created.call_args.kwargs["region_name"] == "us-east-1"


@pytest.mark.property
@PBT
@given(items=passages_strategy(good_score))
def test_property_2_passages_have_one_citation_each(items):
    """Feature: knowledge-base, Property 2. **Validates: Requirements 1.3, 1.4**"""
    out = call("what is a deductible", make_client(to_results(items)), KNOWLEDGE_BASE_MAX_RESULTS="20")
    assert out.count("Source: ") == len(items)
    for i, (text, _) in enumerate(items):
        assert text in out
        assert f"doc{i}.md" in out
        assert f"s3://corpus-bucket/docs/doc{i}.md" in out


@pytest.mark.property
@PBT
@given(items=passages_strategy(good_score, min_size=1, max_size=30), max_results=st.integers(1, 10))
def test_property_3_count_never_exceeds_max(items, max_results):
    """Feature: knowledge-base, Property 3. **Validates: Requirements 1.5**"""
    out = call("q", make_client(to_results(items)), KNOWLEDGE_BASE_MAX_RESULTS=str(max_results))
    assert out.count("Source: ") == min(len(items), max_results)


@pytest.mark.property
@PBT
@given(query=st.text(alphabet=" \t\n\r\x0b\x0c", min_size=0, max_size=20))
def test_property_4_whitespace_query_short_circuits(query):
    """Feature: knowledge-base, Property 4. **Validates: Requirements 1.6, 5.8**"""
    client = make_client([])
    out = call(query, client)
    assert out == _FALLBACK_EMPTY_QUERY
    assert any(ord(c) > 127 for c in out)
    client.retrieve.assert_not_called()


def _client_error():
    return ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "Retrieve")


ERROR_FACTORIES = [
    _client_error,
    lambda: EndpointConnectionError(endpoint_url="https://example.invalid"),
    lambda: ConnectTimeoutError(endpoint_url="https://example.invalid"),
    lambda: ReadTimeoutError(endpoint_url="https://example.invalid"),
    lambda: TimeoutError("timed out"),
    lambda: RuntimeError("boom"),
]


@pytest.mark.property
@PBT
@given(factory=st.sampled_from(ERROR_FACTORIES), query=st.text(min_size=1).filter(lambda s: s.strip()))
def test_property_6_aws_errors_never_propagate(factory, query):
    """Feature: knowledge-base, Property 6. **Validates: Requirements 5.4, 5.8**"""
    client = MagicMock()
    client.retrieve.side_effect = factory()
    out = call(query, client)
    assert out == _FALLBACK_ERROR
    assert any(ord(c) > 127 for c in out)


@pytest.mark.property
@PBT
@given(items=passages_strategy(low_score, min_size=0, max_size=20))
def test_property_7_low_relevance_returns_fallback_only(items):
    """Feature: knowledge-base, Property 7. **Validates: Requirements 5.5, 5.8**"""
    out = call("q", make_client(to_results(items)))
    assert out == _FALLBACK_LOW_RELEVANCE
    assert any(ord(c) > 127 for c in out)
    assert "Source:" not in out


@pytest.mark.property
@PBT
@given(
    query=st.text(alphabet="XYZ0123456789", min_size=10, max_size=40),
    items=passages_strategy(st.floats(0.0, 1.0, allow_nan=False), min_size=1, max_size=15),
)
def test_property_8_logs_metrics_only(query, items):
    """Feature: knowledge-base, Property 8. **Validates: Requirements 6.2, 6.3**"""
    import logging as _logging

    records: list[_logging.LogRecord] = []

    class _Capture(_logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = _Capture(level=logging.DEBUG)
    kb_logger = logging.getLogger("knowledge_base")
    old_level = kb_logger.level
    kb_logger.addHandler(handler)
    kb_logger.setLevel(logging.DEBUG)
    try:
        out = call(query, make_client(to_results(items)), KNOWLEDGE_BASE_MAX_RESULTS="20")
    finally:
        kb_logger.removeHandler(handler)
        kb_logger.setLevel(old_level)

    returned = [(t, s) for t, s in items if s >= THRESHOLD]
    rendered = [r.getMessage() for r in records]
    blob = "\n".join(rendered) + repr([r.__dict__ for r in records])
    assert query not in blob
    for text, _ in items:
        assert text not in blob
    if returned:
        assert out.count("Source: ") == len(returned)
        metrics = [m for m in rendered if "passage_count=" in m]
        assert len(metrics) == 1
        msg = metrics[0]
        assert f"query_length={len(query)}" in msg
        assert f"passage_count={len(returned)}" in msg
        assert f"top_score={max(s for _, s in returned)}" in msg
        latency = float(msg.split("latency_ms=")[1].split()[0])
        assert latency >= 0.0


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------
def test_logger_uses_module_name():
    assert knowledge_base.logger is logging.getLogger("knowledge_base")
    assert knowledge_base.logger.name == knowledge_base.__name__


def test_not_configured_when_id_unset_or_empty(monkeypatch):
    client = make_client([])
    monkeypatch.delenv("KNOWLEDGE_BASE_ID", raising=False)
    with patch.object(knowledge_base, "_get_client", return_value=client):
        assert knowledge_base_tool("hello") == _FALLBACK_NOT_CONFIGURED
        monkeypatch.setenv("KNOWLEDGE_BASE_ID", "")
        assert knowledge_base_tool("hello") == _FALLBACK_NOT_CONFIGURED
    client.retrieve.assert_not_called()


def test_env_overrides_threshold_and_max_results():
    results = [make_result("QQQQQQQQ one", 0.5, "a"), make_result("WWWWWWWW two", 0.7, "b"),
               make_result("JJJJJJJJ three", 0.9, "c")]
    client = make_client(results)
    out = call("q", client, KNOWLEDGE_BASE_RELEVANCE_THRESHOLD="0.6", KNOWLEDGE_BASE_MAX_RESULTS="1")
    assert out.count("Source: ") == 1 and "WWWWWWWW two" in out
    nrs = client.retrieve.call_args.kwargs["retrievalConfiguration"]["vectorSearchConfiguration"]
    assert nrs["numberOfResults"] == 1


def test_default_max_results_is_five():
    items = [("QQQQQQQQ", 0.9)] * 8
    out = call("q", make_client(to_results(items)))
    assert out.count("Source: ") == 5


@pytest.mark.parametrize(
    "name,getter,default",
    [
        ("KNOWLEDGE_BASE_MAX_RESULTS", "_get_max_results", 5),
        ("KNOWLEDGE_BASE_RELEVANCE_THRESHOLD", "_get_relevance_threshold", 0.4),
        ("KNOWLEDGE_BASE_TIMEOUT_SECONDS", "_get_timeout_seconds", 8),
    ],
)
@pytest.mark.parametrize("bad", ["abc", "1.5x", "nan", "-3", "0"])
def test_malformed_env_falls_back_with_warning(name, getter, default, bad, monkeypatch, caplog):
    if name == "KNOWLEDGE_BASE_RELEVANCE_THRESHOLD" and bad in ("-3", "0"):
        pytest.skip("negative/zero thresholds are valid floats")
    monkeypatch.setenv(name, bad)
    with caplog.at_level(logging.WARNING, logger="knowledge_base"):
        assert getattr(knowledge_base, getter)() == default
    assert any(r.levelno == logging.WARNING and name in r.getMessage() for r in caplog.records)


def test_tool_does_not_raise_with_malformed_env(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BASE_MAX_RESULTS", "many")
    monkeypatch.setenv("KNOWLEDGE_BASE_RELEVANCE_THRESHOLD", "high")
    monkeypatch.setenv("KNOWLEDGE_BASE_TIMEOUT_SECONDS", "slow")
    client = make_client([make_result("QQQQQQQQ", 0.9, "a")])
    out = call("q", client)
    assert "Source: a.md" in out


def test_client_creation_failure_returns_error_fallback(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BASE_ID", KB_ID)
    with patch.object(knowledge_base, "create_boto3_client", side_effect=RuntimeError("no creds")):
        assert knowledge_base_tool("q") == _FALLBACK_ERROR


def test_malformed_result_entries_are_skipped():
    results = [{"content": {}}, {"score": "x"}, make_result("QQQQQQQQ ok", 0.9, "good")]
    out = call("q", make_client(results))
    assert out.count("Source: ") == 1 and "good.md" in out


def test_document_name_falls_back_to_metadata():
    item = {"content": {"text": "QQQQQQQQ"}, "score": 0.9,
            "metadata": {"x-amz-bedrock-kb-source-uri": "s3://b/path/guide.pdf"}}
    out = call("q", make_client([item]))
    assert "guide.pdf" in out and "s3://b/path/guide.pdf" in out


def test_client_config_carries_configured_timeout(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BASE_TIMEOUT_SECONDS", "3")
    with patch.object(knowledge_base, "create_boto3_client", return_value=MagicMock()) as factory:
        knowledge_base._get_client()
        knowledge_base._get_client()  # lazy singleton: created once
    assert factory.call_count == 1
    assert factory.call_args.args[0] == "bedrock-agent-runtime"
    cfg = factory.call_args.kwargs["config"]
    assert cfg.connect_timeout == 3 and cfg.read_timeout == 3


def test_default_timeout_config(monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_BASE_TIMEOUT_SECONDS", raising=False)
    with patch.object(knowledge_base, "create_boto3_client", return_value=MagicMock()) as factory:
        knowledge_base._get_client()
    assert factory.call_args.kwargs["config"].read_timeout == 8


def _categories(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "category=" in r.getMessage()]


@pytest.mark.parametrize(
    "case,expected",
    [
        ("empty_query", "category=empty_query"),
        ("not_configured", "category=not_configured"),
        ("error", "category=error"),
        ("low_relevance", "category=low_relevance"),
    ],
)
def test_fallback_category_logged(case, expected, caplog):
    client = make_client([])
    with caplog.at_level(logging.INFO, logger="knowledge_base"):
        if case == "empty_query":
            call("   ", client)
        elif case == "not_configured":
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("KNOWLEDGE_BASE_ID", None)
                with patch.object(knowledge_base, "_get_client", return_value=client):
                    knowledge_base_tool("q")
        elif case == "error":
            client.retrieve.side_effect = _client_error()
            call("q", client)
        else:
            call("q", make_client([make_result("QQQQQQQQ", 0.1, "a")]))
    assert any(expected in m for m in _categories(caplog))


def test_error_log_excludes_query_and_exception_message(caplog):
    client = MagicMock()
    client.retrieve.side_effect = RuntimeError("echo SECRETQUERY")
    with caplog.at_level(logging.DEBUG, logger="knowledge_base"):
        call("SECRETQUERY", client)
    assert "SECRETQUERY" not in caplog.text
