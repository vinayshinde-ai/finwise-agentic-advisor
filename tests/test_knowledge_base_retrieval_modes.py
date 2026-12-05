"""Tests for hybrid search, reranking and metadata filters (task 18.2).

All tests mock the bedrock-agent-runtime client; no AWS calls are made.
"""
from __future__ import annotations

import json
import logging
import os
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import knowledge_base
from knowledge_base import (
    _FALLBACK_ERROR,
    _FALLBACK_LOW_RELEVANCE,
    knowledge_base_tool,
)

KB_ID = "KB12345678"
RERANK_ARN = "arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0"
PBT = settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
ENV_NAMES = (
    "KNOWLEDGE_BASE_ID",
    "KNOWLEDGE_BASE_MAX_RESULTS",
    "KNOWLEDGE_BASE_RELEVANCE_THRESHOLD",
    "KNOWLEDGE_BASE_TIMEOUT_SECONDS",
    "KNOWLEDGE_BASE_SEARCH_TYPE",
    "KNOWLEDGE_BASE_RERANK_MODEL_ARN",
    "KNOWLEDGE_BASE_CANDIDATE_RESULTS",
    "KNOWLEDGE_BASE_RERANK_THRESHOLD",
    "KNOWLEDGE_BASE_METADATA_FILTER",
)
FILTER = {"equals": {"key": "category", "value": "faq"}}


def result(text, score, name="a"):
    return {
        "content": {"text": text},
        "score": score,
        "location": {"type": "S3", "s3Location": {"uri": f"s3://b/docs/{name}.md"}},
    }


def run(client, **env):
    values = {"KNOWLEDGE_BASE_ID": KB_ID, **env}
    with patch.dict(os.environ, values):
        for k in ENV_NAMES:
            if k not in values:
                os.environ.pop(k, None)
        with patch.object(knowledge_base, "_get_client", return_value=client):
            return knowledge_base_tool("what is an ETF")


def client_with(results=None):
    c = MagicMock()
    c.retrieve.return_value = {"retrievalResults": results if results is not None else [result("QQQQ", 0.9)]}
    return c


def client_error(code="ValidationException"):
    return ClientError({"Error": {"Code": code, "Message": "secret query text"}}, "Retrieve")


def vsc(client, call=-1):
    return client.retrieve.call_args_list[call].kwargs["retrievalConfiguration"]["vectorSearchConfiguration"]


@pytest.fixture(autouse=True)
def reset_singleton():
    knowledge_base._bedrock_agent_runtime = None
    yield
    knowledge_base._bedrock_agent_runtime = None


def test_plain_request_shape_unchanged():
    c = client_with()
    run(c)
    assert vsc(c) == {"numberOfResults": 5}


def test_hybrid_request_shape():
    c = client_with()
    run(c, KNOWLEDGE_BASE_SEARCH_TYPE="hybrid")
    assert vsc(c) == {"numberOfResults": 5, "overrideSearchType": "HYBRID"}


def test_rerank_request_shape():
    c = client_with()
    run(c, KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN, KNOWLEDGE_BASE_MAX_RESULTS="3")
    assert vsc(c) == {
        "numberOfResults": 20,
        "rerankingConfiguration": {
            "type": "BEDROCK_RERANKING_MODEL",
            "bedrockRerankingConfiguration": {
                "modelConfiguration": {"modelArn": RERANK_ARN},
                "numberOfRerankedResults": 3,
            },
        },
    }


def test_candidates_never_below_max_results():
    c = client_with()
    run(c, KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN, KNOWLEDGE_BASE_CANDIDATE_RESULTS="2")
    assert vsc(c)["numberOfResults"] == 5


def test_metadata_filter_request_shape():
    c = client_with()
    run(c, KNOWLEDGE_BASE_METADATA_FILTER=json.dumps(FILTER))
    assert vsc(c) == {"numberOfResults": 5, "filter": FILTER}


def test_nested_filter_accepted():
    nested = {"andAll": [FILTER, {"in": {"key": "lang", "value": ["en", "fr"]}}]}
    c = client_with()
    run(c, KNOWLEDGE_BASE_METADATA_FILTER=json.dumps(nested))
    assert vsc(c)["filter"] == nested


def test_hybrid_rejected_retries_with_semantic(caplog):
    c = client_with()
    c.retrieve.side_effect = [client_error(), {"retrievalResults": [result("QQQQ", 0.9)]}]
    with caplog.at_level(logging.INFO, logger="knowledge_base"):
        out = run(c, KNOWLEDGE_BASE_SEARCH_TYPE="HYBRID")
    assert "QQQQ" in out
    assert c.retrieve.call_count == 2
    assert vsc(c, 0)["overrideSearchType"] == "HYBRID"
    assert vsc(c, 1)["overrideSearchType"] == "SEMANTIC"
    assert "search_type=SEMANTIC" in caplog.text
    assert "secret query text" not in caplog.text


def test_rerank_failure_falls_back_to_plain_retrieval(caplog):
    c = client_with()
    c.retrieve.side_effect = [client_error("AccessDeniedException"), {"retrievalResults": [result("QQQQ", 0.7)]}]
    with caplog.at_level(logging.INFO, logger="knowledge_base"):
        out = run(c, KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN)
    assert "QQQQ" in out
    assert "rerankingConfiguration" not in vsc(c, 1)
    assert vsc(c, 1)["numberOfResults"] == 5
    assert "reranked=False" in caplog.text


def test_persistent_failure_returns_error_fallback_without_raising():
    c = client_with()
    c.retrieve.side_effect = client_error()
    out = run(c, KNOWLEDGE_BASE_SEARCH_TYPE="HYBRID", KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN)
    assert out == _FALLBACK_ERROR
    assert c.retrieve.call_count == 3


def test_non_validation_error_without_rerank_does_not_retry():
    c = client_with()
    c.retrieve.side_effect = client_error("ThrottlingException")
    assert run(c, KNOWLEDGE_BASE_SEARCH_TYPE="HYBRID") == _FALLBACK_ERROR
    assert c.retrieve.call_count == 1


@pytest.mark.parametrize(
    "name,bad",
    [
        ("KNOWLEDGE_BASE_SEARCH_TYPE", "FUZZY"),
        ("KNOWLEDGE_BASE_RERANK_MODEL_ARN", "cohere.rerank-v3-5:0"),
        ("KNOWLEDGE_BASE_CANDIDATE_RESULTS", "abc"),
        ("KNOWLEDGE_BASE_CANDIDATE_RESULTS", "-7"),
        ("KNOWLEDGE_BASE_METADATA_FILTER", "{not json"),
        ("KNOWLEDGE_BASE_METADATA_FILTER", '{"bogus": 1}'),
        ("KNOWLEDGE_BASE_METADATA_FILTER", '{"andAll": [{"equals": {"key": "a", "value": 1}}]}'),
    ],
)
def test_malformed_env_falls_back_to_plain_request(name, bad, caplog):
    c = client_with()
    with caplog.at_level(logging.WARNING, logger="knowledge_base"):
        out = run(c, **{name: bad})
    assert "QQQQ" in out
    assert vsc(c) == {"numberOfResults": 5}
    assert "WARNING" in caplog.text
    assert bad not in caplog.text


def test_malformed_rerank_threshold_falls_back_to_default(caplog):
    with patch.dict(os.environ, {"KNOWLEDGE_BASE_RERANK_THRESHOLD": "nan"}):
        with caplog.at_level(logging.WARNING, logger="knowledge_base"):
            assert knowledge_base._get_rerank_threshold() == 0.2
    assert "KNOWLEDGE_BASE_RERANK_THRESHOLD" in caplog.text


def test_defaults():
    with patch.dict(os.environ, {}, clear=True):
        assert knowledge_base._get_search_type() == ""
        assert knowledge_base._get_rerank_model_arn() == ""
        assert knowledge_base._get_candidate_results() == 20
        assert knowledge_base._get_rerank_threshold() == 0.2
        assert knowledge_base._get_metadata_filter() is None


def test_rerank_threshold_applies_when_reranking():
    items = [result("QQQQ", 0.3, "a")]
    # 0.3 is below the vector threshold (0.59) but above the rerank threshold (0.2).
    out = run(client_with(items), KNOWLEDGE_BASE_RELEVANCE_THRESHOLD="0.59", KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN)
    assert "QQQQ" in out
    out = run(client_with(items), KNOWLEDGE_BASE_RELEVANCE_THRESHOLD="0.59")
    assert out == _FALLBACK_LOW_RELEVANCE
    out = run(
        client_with(items),
        KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN,
        KNOWLEDGE_BASE_RERANK_THRESHOLD="0.5",
    )
    assert out == _FALLBACK_LOW_RELEVANCE


def test_vector_threshold_restored_after_rerank_fallback():
    c = client_with()
    c.retrieve.side_effect = [client_error(), {"retrievalResults": [result("QQQQ", 0.3)]}]
    out = run(c, KNOWLEDGE_BASE_RELEVANCE_THRESHOLD="0.59", KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN)
    assert out == _FALLBACK_LOW_RELEVANCE


def test_metrics_log_has_search_type_and_reranked_but_no_text(caplog):
    c = client_with([result("ZZZZSECRETPASSAGE", 0.9)])
    with caplog.at_level(logging.DEBUG, logger="knowledge_base"):
        run(c, KNOWLEDGE_BASE_SEARCH_TYPE="HYBRID", KNOWLEDGE_BASE_RERANK_MODEL_ARN=RERANK_ARN)
    assert "search_type=HYBRID" in caplog.text
    assert "reranked=True" in caplog.text
    assert "ZZZZSECRETPASSAGE" not in caplog.text
    assert "what is an ETF" not in caplog.text


def test_default_metrics_log(caplog):
    with caplog.at_level(logging.INFO, logger="knowledge_base"):
        run(client_with())
    assert "search_type=default reranked=False" in caplog.text


# --- Property test -----------------------------------------------------------
filters = st.one_of(
    st.none(),
    st.just(FILTER),
    st.just({"andAll": [FILTER, {"notEquals": {"key": "k", "value": "v"}}]}),
    st.just("{broken"),
)


@pytest.mark.property
@PBT
@given(
    search=st.sampled_from(["", "HYBRID", "SEMANTIC", "junk"]),
    arn=st.sampled_from(["", RERANK_ARN, "junk"]),
    max_results=st.one_of(st.integers(-5, 150), st.just("x")),
    candidates=st.one_of(st.integers(-5, 150), st.just("x")),
    flt=filters,
)
def test_property_request_shape_always_valid(search, arn, max_results, candidates, flt):
    """Feature: knowledge-base, task 18.2. **Validates: Requirements 1.2, 1.5, 5.8**"""
    env = {
        "KNOWLEDGE_BASE_SEARCH_TYPE": search,
        "KNOWLEDGE_BASE_RERANK_MODEL_ARN": arn,
        "KNOWLEDGE_BASE_MAX_RESULTS": str(max_results),
        "KNOWLEDGE_BASE_CANDIDATE_RESULTS": str(candidates),
    }
    if flt is not None:
        env["KNOWLEDGE_BASE_METADATA_FILTER"] = flt if isinstance(flt, str) else json.dumps(flt)
    c = client_with()
    run(c, **env)
    v = vsc(c)
    assert set(v) <= {"numberOfResults", "overrideSearchType", "filter", "rerankingConfiguration"}
    assert 1 <= v["numberOfResults"] <= 100
    assert v.get("overrideSearchType", "HYBRID") in ("HYBRID", "SEMANTIC")
    if "rerankingConfiguration" in v:
        cfg = v["rerankingConfiguration"]
        assert cfg["type"] == "BEDROCK_RERANKING_MODEL"
        b = cfg["bedrockRerankingConfiguration"]
        assert b["modelConfiguration"]["modelArn"].startswith("arn:")
        assert 1 <= b["numberOfRerankedResults"] <= v["numberOfResults"] <= 100
    elif arn != RERANK_ARN:
        assert "rerankingConfiguration" not in v
    if "filter" in v:
        assert knowledge_base._valid_filter(v["filter"])
