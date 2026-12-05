"""Knowledge base retrieval module - configuration helpers for the Bedrock Knowledge Base tool.

Provides a lazily created ``bedrock-agent-runtime`` client, environment-driven
configuration getters, the internal ``_Passage`` data model, and the fallback
message constants used by the knowledge base tool.
"""

import json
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
_DEFAULT_CANDIDATE_RESULTS: int = 20
# Reranker scores (0-1 relevance) sit on a different scale from vector similarity.
# This conservative starting point is a hedge, not a measured value; re-tune it with
# scripts/evaluate_knowledge_base.py on the target store and reranker.
_DEFAULT_RERANK_THRESHOLD: float = 0.2
_SEARCH_TYPES = ("HYBRID", "SEMANTIC")
_FILTER_LIST_OPERATORS = ("andAll", "orAll")
_FILTER_ATTRIBUTE_OPERATORS = (
    "equals",
    "notEquals",
    "greaterThan",
    "greaterThanOrEquals",
    "lessThan",
    "lessThanOrEquals",
    "in",
    "notIn",
    "startsWith",
    "listContains",
    "stringContains",
)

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


def _get_search_type() -> str:
    """Return KNOWLEDGE_BASE_SEARCH_TYPE (HYBRID, SEMANTIC or "" for Bedrock's choice)."""
    raw = os.environ.get("KNOWLEDGE_BASE_SEARCH_TYPE")
    if raw is None or raw.strip() == "":
        return ""
    value = raw.strip().upper()
    if value not in _SEARCH_TYPES:
        logger.warning("Invalid value for KNOWLEDGE_BASE_SEARCH_TYPE; using default")
        return ""
    return value


def _get_rerank_model_arn() -> str:
    """Return KNOWLEDGE_BASE_RERANK_MODEL_ARN, or "" (reranking off) when unset/malformed."""
    raw = (os.environ.get("KNOWLEDGE_BASE_RERANK_MODEL_ARN") or "").strip()
    if raw and not raw.startswith("arn:"):
        logger.warning("Invalid value for KNOWLEDGE_BASE_RERANK_MODEL_ARN; reranking disabled")
        return ""
    return raw


def _get_candidate_results() -> int:
    """Return KNOWLEDGE_BASE_CANDIDATE_RESULTS (default 20), retrieved before reranking."""
    return _read_number(
        "KNOWLEDGE_BASE_CANDIDATE_RESULTS",
        _DEFAULT_CANDIDATE_RESULTS,
        int,
        lambda v: 1 <= v <= 100,
    )


def _get_rerank_threshold() -> float:
    """Return KNOWLEDGE_BASE_RERANK_THRESHOLD (default 0.2), applied to reranked scores."""
    return _read_number(
        "KNOWLEDGE_BASE_RERANK_THRESHOLD",
        _DEFAULT_RERANK_THRESHOLD,
        float,
        lambda v: math.isfinite(v),
    )


def _valid_filter(node) -> bool:
    """Check a retrieval filter against the Bedrock RetrievalFilter union shape."""
    if not isinstance(node, dict) or len(node) != 1:
        return False
    (op, arg), = node.items()
    if op in _FILTER_LIST_OPERATORS:
        return isinstance(arg, list) and len(arg) >= 2 and all(_valid_filter(c) for c in arg)
    if op in _FILTER_ATTRIBUTE_OPERATORS:
        return (
            isinstance(arg, dict)
            and isinstance(arg.get("key"), str)
            and bool(arg["key"])
            and "value" in arg
        )
    return False


def _get_metadata_filter() -> dict | None:
    """Return the parsed KNOWLEDGE_BASE_METADATA_FILTER, or None when unset or invalid."""
    raw = (os.environ.get("KNOWLEDGE_BASE_METADATA_FILTER") or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        logger.warning("Invalid JSON in KNOWLEDGE_BASE_METADATA_FILTER; no filter applied")
        return None
    if not _valid_filter(parsed):
        logger.warning("Unsupported shape in KNOWLEDGE_BASE_METADATA_FILTER; no filter applied")
        return None
    return parsed


def _build_retrieval_configuration(
    max_results: int,
    search_type: str,
    rerank_model_arn: str,
    candidates: int,
    metadata_filter: dict | None,
) -> dict:
    """Build ``retrievalConfiguration`` for the Retrieve API."""
    vector: dict = {"numberOfResults": max_results}
    if search_type:
        vector["overrideSearchType"] = search_type
    if metadata_filter:
        vector["filter"] = metadata_filter
    if rerank_model_arn:
        vector["numberOfResults"] = min(100, max(candidates, max_results))
        vector["rerankingConfiguration"] = {
            "type": "BEDROCK_RERANKING_MODEL",
            "bedrockRerankingConfiguration": {
                "modelConfiguration": {"modelArn": rerank_model_arn},
                "numberOfRerankedResults": max_results,
            },
        }
    return {"vectorSearchConfiguration": vector}


def _error_code(exc: Exception) -> str:
    return str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))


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
        search_type = _get_search_type()
        rerank_arn = _get_rerank_model_arn()
        metadata_filter = _get_metadata_filter()
        candidates = _get_candidate_results()
        threshold = _get_rerank_threshold() if rerank_arn else _get_relevance_threshold()

        start = time.perf_counter()
        response = None
        # At most two degradations: HYBRID -> SEMANTIC, then drop reranking.
        for _attempt in range(3):
            try:
                response = _get_client().retrieve(
                    knowledgeBaseId=knowledge_base_id,
                    retrievalQuery={"text": query},
                    retrievalConfiguration=_build_retrieval_configuration(
                        max_results, search_type, rerank_arn, candidates, metadata_filter
                    ),
                )
                break
            except Exception as exc:  # ClientError, connection errors, timeouts, etc.
                # Log type only: exception messages could echo request content.
                logger.error(
                    "knowledge_base retrieval failed error_type=%s search_type=%s reranked=%s",
                    type(exc).__name__,
                    search_type or "default",
                    bool(rerank_arn),
                )
                if search_type == "HYBRID" and _error_code(exc) == "ValidationException":
                    logger.warning("knowledge_base retrying with search_type=SEMANTIC")
                    search_type = "SEMANTIC"
                elif _error_code(exc) and rerank_arn:
                    logger.warning("knowledge_base retrying without reranking")
                    rerank_arn = ""
                    threshold = _get_relevance_threshold()
                else:
                    _log_fallback("error")
                    return _FALLBACK_ERROR
        if response is None:
            _log_fallback("error")
            return _FALLBACK_ERROR
        latency_ms = (time.perf_counter() - start) * 1000.0

        passages = [p for p in _parse_passages(response) if p.score >= threshold]
        if rerank_arn:
            passages.sort(key=lambda p: p.score, reverse=True)
        passages = passages[:max_results]

        if not passages:
            _log_fallback("low_relevance")
            return _FALLBACK_LOW_RELEVANCE

        logger.info(
            "knowledge_base retrieval query_length=%d passage_count=%d top_score=%s latency_ms=%.1f "
            "search_type=%s reranked=%s",
            len(query),
            len(passages),
            max(p.score for p in passages),
            latency_ms,
            search_type or "default",
            bool(rerank_arn),
        )
        return _format_passages(passages)
    except Exception as exc:  # the tool must never raise
        logger.error("knowledge_base unexpected failure error_type=%s", type(exc).__name__)
        _log_fallback("error")
        return _FALLBACK_ERROR
