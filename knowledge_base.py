"""Knowledge base retrieval module - configuration helpers for the Bedrock Knowledge Base tool.

Provides a lazily created ``bedrock-agent-runtime`` client, environment-driven
configuration getters, the internal ``_Passage`` data model, and the fallback
message constants used by the knowledge base tool.
"""

import logging
import math
import os
import time
from dataclasses import dataclass

from botocore.config import Config
from strands import tool

from config import create_boto3_client

logger = logging.getLogger(__name__)

# Documented defaults (overridable through environment variables).
_DEFAULT_MAX_RESULTS: int = 5
_DEFAULT_RELEVANCE_THRESHOLD: float = 0.4
_DEFAULT_TIMEOUT_SECONDS: int = 8

# Fallback messages, each with an emoji indicator.
_FALLBACK_EMPTY_QUERY = "🔍 Please provide a question so I can search the knowledge base."
_FALLBACK_NOT_CONFIGURED = "⚠️ The knowledge base is currently unavailable."
_FALLBACK_LOW_RELEVANCE = "🔍 I couldn't find a relevant source for that question in the knowledge base."
_FALLBACK_ERROR = "⚠️ The knowledge base is temporarily unavailable. Please try again shortly."

_bedrock_agent_runtime = None  # lazy singleton, created on first use


def _get_client():
    """Return the shared bedrock-agent-runtime client, creating it on first use."""
    global _bedrock_agent_runtime
    if _bedrock_agent_runtime is None:
        timeout = _get_timeout_seconds()
        _bedrock_agent_runtime = create_boto3_client(
            "bedrock-agent-runtime",
            config=Config(
                connect_timeout=timeout,
                read_timeout=timeout,
                retries={"max_attempts": 2},
            ),
        )
    return _bedrock_agent_runtime


def _get_knowledge_base_id() -> str | None:
    """Return KNOWLEDGE_BASE_ID, or None when unset or empty."""
    return os.environ.get("KNOWLEDGE_BASE_ID") or None


def _read_number(name: str, default, cast, valid):
    """Read a numeric env var; fall back to ``default`` with a warning if malformed.

    The raw value is not logged (only the variable name), so nothing sensitive leaks.
    """
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = cast(raw.strip())
    except (TypeError, ValueError):
        logger.warning("Invalid value for %s; using default %s", name, default)
        return default
    if not valid(value):
        logger.warning("Out-of-range value for %s; using default %s", name, default)
        return default
    return value


def _get_max_results() -> int:
    """Return KNOWLEDGE_BASE_MAX_RESULTS (default 5); invalid values fall back to default."""
    return _read_number(
        "KNOWLEDGE_BASE_MAX_RESULTS", _DEFAULT_MAX_RESULTS, int, lambda v: 1 <= v <= 100
    )


def _get_relevance_threshold() -> float:
    """Return KNOWLEDGE_BASE_RELEVANCE_THRESHOLD (default 0.4); invalid values fall back."""
    return _read_number(
        "KNOWLEDGE_BASE_RELEVANCE_THRESHOLD",
        _DEFAULT_RELEVANCE_THRESHOLD,
        float,
        lambda v: math.isfinite(v),
    )


def _get_timeout_seconds() -> int:
    """Return KNOWLEDGE_BASE_TIMEOUT_SECONDS (default 8); invalid values fall back."""
    return _read_number(
        "KNOWLEDGE_BASE_TIMEOUT_SECONDS", _DEFAULT_TIMEOUT_SECONDS, int, lambda v: v > 0
    )


@dataclass(frozen=True)
class _Passage:
    """A retrieved passage with its citation details."""

    text: str
    score: float
    document_name: str
    s3_uri: str


def _log_fallback(category: str) -> None:
    """Log the fallback reason category (never the query)."""
    logger.info("knowledge_base fallback category=%s", category)


def _document_name(s3_uri: str, metadata: dict) -> str:
    """Derive a document name from the S3 URI's last path segment, else metadata."""
    uri = s3_uri or str(metadata.get("x-amz-bedrock-kb-source-uri") or "")
    name = uri.rstrip("/").rsplit("/", 1)[-1] if uri else ""
    return name or "unknown"


def _parse_passages(response: dict) -> list[_Passage]:
    """Parse ``retrievalResults`` into passages, skipping malformed entries."""
    passages: list[_Passage] = []
    for item in response.get("retrievalResults") or []:
        try:
            text = item["content"]["text"]
            score = float(item["score"])
            metadata = item.get("metadata") or {}
            s3_uri = ((item.get("location") or {}).get("s3Location") or {}).get("uri") or str(
                metadata.get("x-amz-bedrock-kb-source-uri") or ""
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not isinstance(text, str) or not math.isfinite(score):
            continue
        passages.append(
            _Passage(
                text=text,
                score=score,
                document_name=_document_name(s3_uri, metadata),
                s3_uri=s3_uri,
            )
        )
    return passages


def _format_passages(passages: list[_Passage]) -> str:
    """Format passages with exactly one citation line each."""
    blocks = [
        f"{p.text}\nSource: {p.document_name} ({p.s3_uri})" for p in passages
    ]
    return "\n\n".join(blocks)


@tool
def knowledge_base_tool(query: str) -> str:
    """Search the curated financial knowledge base (glossary, FAQ, disclaimers,
    product guides) and return relevant passages with source citations.

    Args:
        query: The question or topic to look up in the knowledge base.

    Returns:
        Passages with source citations, or a friendly fallback message.
    """
    try:
        if not isinstance(query, str) or not query.strip():
            _log_fallback("empty_query")
            return _FALLBACK_EMPTY_QUERY

        knowledge_base_id = _get_knowledge_base_id()
        if knowledge_base_id is None:
            _log_fallback("not_configured")
            return _FALLBACK_NOT_CONFIGURED

        max_results = _get_max_results()
        threshold = _get_relevance_threshold()

        start = time.perf_counter()
        try:
            response = _get_client().retrieve(
                knowledgeBaseId=knowledge_base_id,
                retrievalQuery={"text": query},
                retrievalConfiguration={
                    "vectorSearchConfiguration": {"numberOfResults": max_results}
                },
            )
        except Exception as exc:  # ClientError, connection errors, timeouts, etc.
            # Log type only: exception messages could echo request content.
            logger.error(
                "knowledge_base retrieval failed error_type=%s", type(exc).__name__
            )
            _log_fallback("error")
            return _FALLBACK_ERROR
        latency_ms = (time.perf_counter() - start) * 1000.0

        passages = [p for p in _parse_passages(response) if p.score >= threshold]
        passages = passages[:max_results]

        if not passages:
            _log_fallback("low_relevance")
            return _FALLBACK_LOW_RELEVANCE

        logger.info(
            "knowledge_base retrieval query_length=%d passage_count=%d top_score=%s latency_ms=%.1f",
            len(query),
            len(passages),
            max(p.score for p in passages),
            latency_ms,
        )
        return _format_passages(passages)
    except Exception as exc:  # the tool must never raise
        logger.error("knowledge_base unexpected failure error_type=%s", type(exc).__name__)
        _log_fallback("error")
        return _FALLBACK_ERROR
