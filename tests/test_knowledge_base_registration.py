"""Tests for wiring knowledge_base_tool into the orchestrator (tasks 4.1-4.3).

Everything is mocked; no AWS calls are made.

Validates: Requirements 4.1, 4.2, 4.3, 4.4, 4.6, 4.7, 4.8, 5.2, 8.7
"""

from __future__ import annotations

import importlib
import sys
from unittest.mock import MagicMock, patch

import pytest

import request_factory
from request_factory import ORCHESTRATOR_PROMPT, create_request_context


def _tool_name(t) -> str:
    return getattr(t, "tool_name", getattr(t, "__name__", str(t)))


@pytest.fixture
def restore_factory_state():
    """Restore request_factory module state mutated by register_tools / model init."""
    saved_tools = list(request_factory._AGENT_TOOLS)
    saved_model = request_factory._bedrock_model
    yield
    request_factory._AGENT_TOOLS = saved_tools
    request_factory._bedrock_model = saved_model


class TestMainRegistration:
    def test_main_registers_knowledge_base_tool(self, restore_factory_state):
        """main.py passes knowledge_base_tool to register_tools() (Req 4.1, 8.7)."""
        sys.modules.pop("main", None)
        try:
            with patch("request_factory.register_tools") as mock_register:
                importlib.import_module("main")
        finally:
            sys.modules.pop("main", None)

        mock_register.assert_called_once()
        registered = mock_register.call_args.args[0]
        names = [_tool_name(t) for t in registered]
        assert "knowledge_base_tool" in names
        # Existing tools remain registered
        assert "budget_agent_tool" in names
        assert "financial_analysis_agent_tool" in names

    def test_registered_tool_is_the_knowledge_base_module_tool(
        self, restore_factory_state
    ):
        import knowledge_base

        sys.modules.pop("main", None)
        try:
            with patch("request_factory.register_tools") as mock_register:
                importlib.import_module("main")
        finally:
            sys.modules.pop("main", None)

        assert knowledge_base.knowledge_base_tool in mock_register.call_args.args[0]


class TestPerRequestAgentTools:
    async def test_per_request_agent_receives_knowledge_tool(
        self, restore_factory_state
    ):
        """The Agent built per request carries the registered knowledge tool (Req 4.1)."""
        from knowledge_base import knowledge_base_tool

        request_factory.register_tools([knowledge_base_tool])
        captured = {}

        async def _empty_stream(_message):
            return
            yield  # pragma: no cover - makes this an async generator

        def _fake_agent(**kwargs):
            captured.update(kwargs)
            agent = MagicMock()
            agent.stream_async = _empty_stream
            return agent

        with patch("request_factory.Agent", side_effect=_fake_agent), patch(
            "request_factory._get_bedrock_model", return_value=MagicMock()
        ):
            async for _ in create_request_context("What is a deductible?", "u", "s", None):
                pass

        assert knowledge_base_tool in captured["tools"]


class TestOrchestratorPrompt:
    def test_prompt_mentions_knowledge_tool_and_citations(self):
        assert "knowledge_base_tool" in ORCHESTRATOR_PROMPT
        lowered = ORCHESTRATOR_PROMPT.lower()
        for topic in ("definition", "policy explanation", "disclaimer", "product guide", "faq"):
            assert topic in lowered
        assert "citation" in lowered

    def test_prompt_uses_registered_budget_tool_name(self):
        """Prompt names budget_agent_tool, not the unregistered budget_agent."""
        assert "budget_agent_tool" in ORCHESTRATOR_PROMPT
        assert "budget_agent**" not in ORCHESTRATOR_PROMPT

    async def test_prompt_unchanged_across_requests(self, restore_factory_state):
        """ORCHESTRATOR_PROMPT is not mutated and is reused as-is (Req 4.8)."""
        prompt_before = request_factory.ORCHESTRATOR_PROMPT
        value_before = str(prompt_before)
        prompts = []

        async def _empty_stream(_message):
            return
            yield  # pragma: no cover

        def _fake_agent(**kwargs):
            prompts.append(kwargs["system_prompt"])
            agent = MagicMock()
            agent.stream_async = _empty_stream
            return agent

        with patch("request_factory.Agent", side_effect=_fake_agent), patch(
            "request_factory._get_bedrock_model", return_value=MagicMock()
        ):
            for i in range(2):
                async for _ in create_request_context("What is APR?", f"u{i}", "s", None):
                    pass

        assert prompts == [value_before, value_before]
        assert request_factory.ORCHESTRATOR_PROMPT is prompt_before
        assert request_factory.ORCHESTRATOR_PROMPT == value_before


class TestSynthesisModel:
    def test_shared_model_is_guardrailed_nova_pro_at_zero_temperature(
        self, restore_factory_state
    ):
        """Synthesis model: Nova Pro, temperature 0.0, guardrail set (Req 4.7, 5.2)."""
        request_factory._bedrock_model = None
        with patch("request_factory.BedrockModel") as mock_model_cls, patch(
            "request_factory.get_guardrail_id", return_value="gr-test123"
        ):
            model = request_factory._get_bedrock_model()
            again = request_factory._get_bedrock_model()

        mock_model_cls.assert_called_once()
        kwargs = mock_model_cls.call_args.kwargs
        assert kwargs["model_id"] == "us.amazon.nova-pro-v1:0"
        assert kwargs["temperature"] == 0.0
        assert kwargs["guardrail_id"] == "gr-test123"
        assert kwargs["guardrail_id"] is not None
        assert model is again  # shared singleton
