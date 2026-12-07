"""Request Factory module - thread-safe per-request agent context creation.

This module replaces the unsafe pattern of mutating orchestrator_agent.system_prompt
on every request. Instead, it:
1. Keeps ORCHESTRATOR_PROMPT as an immutable module constant
2. Creates per-request Agent instances with isolated conversation history
3. Builds enhanced prompts in local variables only
4. Accepts tools via register_tools() to avoid circular imports with main.py
5. Handles Bedrock Guardrail PROMPT_ATTACK responses with generic refusal

Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 9.4
"""

import asyncio
import logging
from typing import AsyncGenerator, Optional

from strands import Agent
from strands.models import BedrockModel
from strands.agent.conversation_manager import SummarizingConversationManager
from bedrock_agentcore.memory import MemoryClient
from botocore.exceptions import ClientError

from config import REQUIRED_REGION
from caller_identity import CallerIdentity
from utils import get_guardrail_id
from utils.guardrail import BLOCKED_INPUT_MESSAGING, BLOCKED_OUTPUTS_MESSAGING

# Both guardrail blocked messages start with this text.
_BLOCKED_PREFIX = "I can't help with that request"

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Generic refusal message for guardrail PROMPT_ATTACK interventions.
# This message intentionally reveals nothing about guardrail IDs, config, or
# detection methodology - Requirement 9.4
# ---------------------------------------------------------------------------
GUARDRAIL_REFUSAL_MESSAGE: str = (
    "I'm unable to process this request. Please rephrase your question."
)

# ---------------------------------------------------------------------------
# Immutable module constant - the base orchestrator system prompt.
# This value is NEVER modified after module initialization.
# ---------------------------------------------------------------------------
ORCHESTRATOR_PROMPT: str = (
    "You are a comprehensive financial advisor orchestrator that coordinates "
    "between specialized financial agents to provide complete financial guidance. \n\n"
    "Your specialized tools are:\n"
    "1. **budget_agent_tool**: Handles budgeting, spending analysis, savings "
    "recommendations, and expense tracking\n"
    "2. **financial_analysis_agent_tool**: Handles investment analysis, stock "
    "research, portfolio creation, and performance comparisons\n"
    "3. **knowledge_base_tool**: Searches the curated knowledge base (financial "
    "glossary, FAQ, standard disclaimers, and insurance product guides) and "
    "returns passages with source citations\n\n"
    "Guidelines for using your tools:\n"
    "- Use **budget_agent_tool** for questions about: budgets, spending habits, "
    "expense tracking, savings goals, debt management\n"
    "- Use **financial_analysis_agent_tool** for questions about: stocks, "
    "investments, portfolios, market analysis, investment recommendations\n"
    "- Use **knowledge_base_tool** for questions asking for: definitions of "
    "financial or insurance terms, policy explanations, disclaimers, product "
    "guide content, and FAQ answers\n"
    "- Do not call **knowledge_base_tool** for budget planning, spending "
    "analysis, or stock research questions on their own\n"
    "- You can use several tools together for comprehensive financial planning\n"
    "- When **knowledge_base_tool** returns sources, include those citations "
    "(document name and S3 URI) in your final answer. If it reports that no "
    "relevant source was found or that the knowledge base is unavailable, say "
    "so and do not invent a source\n"
    "- Always provide a cohesive summary that combines insights from multiple "
    "tools when applicable\n"
    "- Maintain a helpful, professional tone and include appropriate disclaimers "
    "about financial advice\n"
    "- NEVER state stock prices, returns, percentages or other market figures "
    "unless **financial_analysis_agent_tool** returned them in THIS turn. Earlier "
    "turns of the conversation are context only: when a follow-up changes the "
    "tickers, the time period or the amount (for example 'now over 1 year'), call "
    "**financial_analysis_agent_tool** again with the full request. Do not reuse, "
    "estimate or round numbers from earlier answers\n\n"
    "When a user asks a question:\n"
    "1. Determine which tool(s) are most appropriate\n"
    "2. Call the relevant tool(s) with focused queries\n"
    "3. Synthesize the responses into a coherent, comprehensive answer\n"
    "4. Provide actionable next steps when possible"
)

# ---------------------------------------------------------------------------
# Model configuration - lazily initialized to avoid import-time AWS calls
# that can fail in AgentCore containers before IAM permissions propagate.
# ---------------------------------------------------------------------------
_bedrock_model = None


def _get_bedrock_model() -> BedrockModel:
    """Get or lazily initialize the BedrockModel singleton."""
    global _bedrock_model
    if _bedrock_model is None:
        _bedrock_model = BedrockModel(
            model_id="us.amazon.nova-pro-v1:0",
            region_name=REQUIRED_REGION,
            temperature=0.0,
            guardrail_id=get_guardrail_id(),
            guardrail_version="DRAFT",
            guardrail_trace="enabled",
        )
    return _bedrock_model

# ---------------------------------------------------------------------------
# Tool registry - populated via register_tools() from main.py at startup.
# This avoids circular imports since main.py imports from request_factory,
# and request_factory no longer imports from main.py.
# ---------------------------------------------------------------------------
_AGENT_TOOLS: list = []


def register_tools(tools: list) -> None:
    """Register agent tools for use in per-request agent instances.

    This function must be called once at application startup (from main.py)
    to provide the tool functions that the orchestrator agent uses.
    This breaks the circular import between main.py and request_factory.py.

    Args:
        tools: List of @tool decorated callable functions.
    """
    global _AGENT_TOOLS
    _AGENT_TOOLS = list(tools)
    logger.info("Request factory tools registered: %d tool(s)", len(_AGENT_TOOLS))


# Memory query timeout in seconds
_MEMORY_TIMEOUT_SECONDS: float = 5.0


async def _query_memory(
    memory_id: str,
    user_message: str,
    actor_id: str,
) -> Optional[str]:
    """Query MemoryClient for relevant context with a 5-second timeout.

    Args:
        memory_id: The AgentCore memory identifier.
        user_message: The user's query to find relevant memories for.
        actor_id: The user identifier for namespace scoping.

    Returns:
        A formatted memory context string, or None if query fails or times out.
    """
    try:
        memory_context = await asyncio.wait_for(
            asyncio.to_thread(
                _fetch_memory_records, memory_id, user_message, actor_id
            ),
            timeout=_MEMORY_TIMEOUT_SECONDS,
        )
        return memory_context
    except asyncio.TimeoutError:
        logger.warning(
            "MemoryClient query timed out after %.1f seconds for actor_id=%s",
            _MEMORY_TIMEOUT_SECONDS,
            actor_id,
        )
        return None
    except Exception as exc:
        logger.warning(
            "MemoryClient query failed for actor_id=%s: %s",
            actor_id,
            str(exc),
        )
        return None


def _fetch_memory_records(
    memory_id: str,
    user_message: str,
    actor_id: str,
) -> Optional[str]:
    """Synchronous helper to fetch memory records from MemoryClient.

    Returns:
        Formatted memory context string, or None if no records found.
    """
    memory_client = MemoryClient()
    relevant_memories = memory_client.retrieve_memories(
        memory_id=memory_id,
        namespace=f"finance/user/{actor_id}/facts",
        query=user_message,
        top_k=5,
    )

    if not relevant_memories:
        return None

    memory_context = "\n\nRelevant user information from previous conversations:\n"
    for record in relevant_memories:
        # retrieve_memories returns records whose content is nested as
        # {"content": {"text": "..."}}; fall back gracefully for other shapes.
        content = record.get("content", "")
        if isinstance(content, dict):
            content = content.get("text", "")
        if content:
            memory_context += f"- {content}\n"

    return memory_context


# ---------------------------------------------------------------------------
# Short-term (session) memory: the last turns of this conversation, read back
# from AgentCore Memory events so follow-up questions keep their context.
# Events are keyed by actor_id (the verified user) and session_id, so a user
# can only ever load their own session.
# ---------------------------------------------------------------------------
_SESSION_HISTORY_TURNS: int = 5
_SESSION_HISTORY_MAX_CHARS: int = 4000


def _is_blocked_response(text: str) -> bool:
    """True when the text is a guardrail blocked message or the generic refusal."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    return cleaned in (GUARDRAIL_REFUSAL_MESSAGE, BLOCKED_INPUT_MESSAGING, BLOCKED_OUTPUTS_MESSAGING) or (
        cleaned.startswith(_BLOCKED_PREFIX) and len(cleaned) <= len(BLOCKED_INPUT_MESSAGING) + 50
    )


def _event_text(event: dict, role: str) -> str:
    """Return the text of the conversational payload with the given role in an event."""
    for item in event.get("payload") or []:
        conv = item.get("conversational") if isinstance(item, dict) else None
        if conv and conv.get("role") == role:
            content = conv.get("content") or {}
            text = content.get("text", "") if isinstance(content, dict) else ""
            return (text or "")[:_SESSION_HISTORY_MAX_CHARS]
    return ""


def _fetch_session_history(memory_id: str, actor_id: str, session_id: str) -> list:
    """Return the last turns of this session as Strands messages (oldest first).

    Only events holding both a user and an assistant message are used, so the
    history always alternates user/assistant as the Converse API requires.
    """
    events = MemoryClient().list_events(
        memory_id=memory_id,
        actor_id=actor_id,
        session_id=session_id,
        max_results=_SESSION_HISTORY_TURNS * 4,
    )
    events = sorted(events or [], key=lambda e: str(e.get("eventTimestamp", "")))
    messages: list = []
    for event in events[-_SESSION_HISTORY_TURNS:]:
        user_text = _event_text(event, "USER")
        assistant_text = _event_text(event, "ASSISTANT")
        # Skip blocked turns: the guardrail checks the whole conversation, so a
        # blocked question in history would block every later question too.
        if user_text and assistant_text and not _is_blocked_response(assistant_text):
            messages.append({"role": "user", "content": [{"text": user_text}]})
            messages.append({"role": "assistant", "content": [{"text": assistant_text}]})
    return messages


async def _load_session_history(memory_id: str, actor_id: str, session_id: str) -> list:
    """Load session history with the memory timeout; return [] on any failure."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_fetch_session_history, memory_id, actor_id, session_id),
            timeout=_MEMORY_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.warning("Session history load timed out for actor_id=%s", actor_id)
        return []
    except Exception as exc:
        logger.warning("Session history load failed for actor_id=%s: %s", actor_id, str(exc))
        return []


def _create_per_request_agent(enhanced_prompt: str, history: Optional[list] = None) -> Agent:
    """Create a fresh Agent instance for an individual request.

    This ensures complete isolation - each request gets its own conversation
    history and system prompt. No module-level agent state is ever mutated.

    Args:
        enhanced_prompt: The system prompt to use (base + optional memory context).

    Returns:
        A new Agent instance with isolated state.
    """
    return Agent(
        model=_get_bedrock_model(),
        system_prompt=enhanced_prompt,
        tools=_AGENT_TOOLS,
        messages=list(history or []),
        conversation_manager=SummarizingConversationManager(
            summary_ratio=0.3,
            preserve_recent_messages=5,
        ),
    )


def _is_guardrail_intervention(error_code: str, error_message: str) -> bool:
    """Determine if a ClientError represents a Bedrock Guardrail intervention.

    Checks for known error codes and message patterns that indicate the
    guardrail blocked the request due to PROMPT_ATTACK or content policy.

    Args:
        error_code: The AWS error code from the ClientError response.
        error_message: The full error message string.

    Returns:
        True if the error is a guardrail intervention, False otherwise.
    """
    # Known error codes for guardrail interventions
    guardrail_error_codes = {
        "ValidationException",
        "AccessDeniedException",
    }

    error_message_lower = error_message.lower()

    # Check for explicit guardrail-related keywords in the message
    guardrail_indicators = [
        "guardrail",
        "prompt_attack",
        "content policy",
        "content filtered",
        "guardrails_intervened",
    ]

    if error_code in guardrail_error_codes:
        if any(indicator in error_message_lower for indicator in guardrail_indicators):
            return True

    return False


_THINKING_OPEN = "<thinking>"
_THINKING_CLOSE = "</thinking>"


def _partial_tag_suffix_len(text: str, tag: str) -> int:
    """Length of the longest suffix of text that is a proper prefix of tag.

    Comparison is case-insensitive. This is the minimum amount of text that
    must be held back because it may be the start of a tag split across chunks.
    """
    lowered = text.lower()
    for size in range(min(len(tag) - 1, len(lowered)), 0, -1):
        if tag.startswith(lowered[-size:]):
            return size
    return 0


class _ThinkingFilter:
    """Streaming filter that removes ``<thinking>...</thinking>`` blocks.

    Nova Pro emits reasoning inside thinking tags before its answer. The filter
    removes each block (tags included, case-insensitive), handles tags split
    across chunk boundaries, drops an unclosed block at end of stream, and
    strips the whitespace that directly follows a removed block.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._inside = False
        self._strip_leading = False

    def feed(self, chunk: str) -> str:
        """Consume a chunk and return the text that is safe to emit."""
        self._buffer += chunk
        out: list[str] = []
        while True:
            if self._inside:
                idx = self._buffer.lower().find(_THINKING_CLOSE)
                if idx == -1:
                    keep = _partial_tag_suffix_len(self._buffer, _THINKING_CLOSE)
                    self._buffer = self._buffer[len(self._buffer) - keep:]
                    break
                self._buffer = self._buffer[idx + len(_THINKING_CLOSE):]
                self._inside = False
                self._strip_leading = True
                continue

            if self._strip_leading:
                self._buffer = self._buffer.lstrip()
                if not self._buffer:
                    break
                self._strip_leading = False

            idx = self._buffer.lower().find(_THINKING_OPEN)
            if idx != -1:
                out.append(self._buffer[:idx])
                self._buffer = self._buffer[idx + len(_THINKING_OPEN):]
                self._inside = True
                continue

            keep = _partial_tag_suffix_len(self._buffer, _THINKING_OPEN)
            cut = len(self._buffer) - keep
            out.append(self._buffer[:cut])
            self._buffer = self._buffer[cut:]
            break
        return "".join(out)

    def flush(self) -> str:
        """Return held-back text at end of stream; drop an unclosed block."""
        remainder = "" if self._inside else self._buffer
        self._buffer = ""
        self._inside = False
        return remainder


async def create_request_context(
    user_message: str,
    actor_id: str,
    session_id: str,
    memory_id: Optional[str],
    identity: Optional[CallerIdentity] = None,
) -> AsyncGenerator[str, None]:
    """Create an isolated request context and stream the response.

    This function:
    1. Queries MemoryClient for relevant context (with 5s timeout)
    2. Constructs an enhanced prompt in a LOCAL variable (never mutates module state)
    3. Creates a per-request Agent instance with isolated conversation history
    4. Streams the response as an AsyncGenerator yielding SSE chunks
    5. Handles Bedrock Guardrail PROMPT_ATTACK with generic refusal (Req 9.4)
    6. Stores conversation in memory after response completes

    The module-level state is NEVER mutated.

    Args:
        user_message: The user's input message.
        actor_id: Identifier for the user (for memory namespacing).
        session_id: Session identifier for memory event correlation.
        memory_id: Optional AgentCore memory ID. If None, skips memory lookup.
        identity: Caller identity from the runtime-validated access token. When
            present it replaces ``actor_id`` (so memory is keyed to the verified
            user) and enables the per-user customer data tools.

    Yields:
        String chunks from the agent's streaming response.

    Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 9.4
    """
    # Step 0: The verified identity wins over the client-supplied actor_id
    if identity is not None:
        actor_id = identity.customer_id

    # Step 1: Long-term facts and this session's recent turns, loaded in parallel
    memory_context: Optional[str] = None
    history: list = []
    if memory_id:
        memory_context, history = await asyncio.gather(
            _query_memory(memory_id, user_message, actor_id),
            _load_session_history(memory_id, actor_id, session_id),
        )

    # Step 2: Build enhanced prompt in a LOCAL variable - never mutate module state
    if memory_context:
        enhanced_prompt: str = ORCHESTRATOR_PROMPT + memory_context
    else:
        enhanced_prompt = ORCHESTRATOR_PROMPT

    # Step 3: Create a per-request agent with isolated conversation history
    request_agent = _create_per_request_agent(enhanced_prompt, history)

    # Step 4: Stream response with guardrail intervention handling
    full_response = ""
    thinking_filter = _ThinkingFilter()
    try:
        async for event in request_agent.stream_async(user_message):
            if "data" in event:
                chunk = thinking_filter.feed(event["data"])
                if chunk:
                    full_response += chunk
                    yield chunk
        tail = thinking_filter.flush()
        if tail:
            full_response += tail
            yield tail
    except ClientError as exc:
        # Handle Bedrock Guardrails PROMPT_ATTACK or AccessDenied from guardrail
        # Return generic refusal without leaking guardrail config - Req 9.4
        error_code = exc.response.get("Error", {}).get("Code", "")
        error_message = str(exc)

        if _is_guardrail_intervention(error_code, error_message):
            logger.warning(
                "Guardrail intervention detected for actor_id=%s: code=%s",
                actor_id,
                error_code,
            )
            yield GUARDRAIL_REFUSAL_MESSAGE
            return
        else:
            # Re-raise non-guardrail ClientErrors
            logger.error(
                "Bedrock ClientError for actor_id=%s: %s",
                actor_id,
                error_message,
            )
            raise
    except Exception as exc:
        # Check if the exception message indicates a guardrail intervention
        exc_str = str(exc).lower()
        if "guardrail" in exc_str or "prompt_attack" in exc_str:
            logger.warning(
                "Guardrail exception detected for actor_id=%s: %s",
                actor_id,
                type(exc).__name__,
            )
            yield GUARDRAIL_REFUSAL_MESSAGE
            return
        raise

    # Step 5: Store conversation in memory (post-response, non-blocking).
    # Blocked turns are not stored, so they cannot poison later turns.
    if memory_id and not _is_blocked_response(full_response):
        try:
            await asyncio.to_thread(
                _store_memory_event,
                memory_id,
                actor_id,
                session_id,
                user_message,
                full_response,
            )
        except Exception as exc:
            logger.warning(
                "Failed to store memory event for actor_id=%s: %s",
                actor_id,
                str(exc),
            )


def _store_memory_event(
    memory_id: str,
    actor_id: str,
    session_id: str,
    user_message: str,
    full_response: str,
) -> None:
    """Synchronous helper to store a conversation event in memory.

    Args:
        memory_id: The AgentCore memory identifier.
        actor_id: The user identifier.
        session_id: The session identifier.
        user_message: The original user message.
        full_response: The complete agent response.
    """
    memory_client = MemoryClient()
    memory_client.create_event(
        memory_id=memory_id,
        actor_id=actor_id,
        session_id=session_id,
        messages=[
            (user_message, "USER"),
            (full_response, "ASSISTANT"),
        ],
    )
