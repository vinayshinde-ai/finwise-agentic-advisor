"""Tests that sub-agent tools use a fresh Agent per call (task 16.1).
Everything is mocked; no AWS calls are made.
"""
from __future__ import annotations
import asyncio
import importlib
import sys
from unittest.mock import MagicMock, patch
import pytest
import request_factory
from budget_agent import FinancialReport
SECRET = "boom-secret-internal-detail"
@pytest.fixture
def main_module():
    """Import main with tool registration patched so global factory state is untouched."""
    saved_tools = list(request_factory._AGENT_TOOLS)
    sys.modules.pop("main", None)
    with patch("request_factory.register_tools"):
        mod = importlib.import_module("main")
    yield mod
    sys.modules.pop("main", None)
    request_factory._AGENT_TOOLS = saved_tools
def _report():
    return FinancialReport(
        monthly_income=1.0, budget_categories=[], recommendations=[], financial_health_score=5
    )
class _FakeAgent:
    """Records every prompt into its own history, like a real Agent's messages."""
    def __init__(self):
        self.messages: list = []
    def structured_output(self, output_model, prompt):
        self.messages.append(prompt)
        return _report()
    def __call__(self, prompt):
        self.messages.append(prompt)
        return f"answer:{prompt}"
class TestFactories:
    def test_module_level_names_still_exist(self):
        import budget_agent
        import financial_analysis_agent
        assert budget_agent.budget_agent is not None
        assert financial_analysis_agent.financial_analysis_agent is not None
        assert callable(budget_agent.create_budget_agent)
        assert callable(financial_analysis_agent.create_financial_analysis_agent)
    def test_factories_return_new_instances_with_empty_history(self):
        import budget_agent as b
        import financial_analysis_agent as f
        b1, b2 = b.create_budget_agent(), b.create_budget_agent()
        f1, f2 = f.create_financial_analysis_agent(), f.create_financial_analysis_agent()
        assert b1 is not b2 and b1 is not b.budget_agent
        assert f1 is not f2 and f1 is not f.financial_analysis_agent
        assert b1.messages == [] and f1.messages == []
        assert b1.messages is not b2.messages
        assert f1.messages is not f2.messages
    def test_factory_agents_share_stateless_model(self):
        import budget_agent as b
        assert b.create_budget_agent().model is b.bedrock_model
class TestFreshAgentPerCall:
    def test_budget_tool_uses_new_agent_each_call(self, main_module):
        created = []
        def factory():
            a = _FakeAgent()
            created.append(a)
            return a
        with patch.object(main_module, "create_budget_agent", factory):
            main_module.budget_agent_tool("first user")
            main_module.budget_agent_tool("second user")
        assert len(created) == 2 and created[0] is not created[1]
        assert created[1].messages == ["second user"]
    def test_financial_tool_uses_new_agent_each_call(self, main_module):
        created = []
        def factory():
            a = _FakeAgent()
            created.append(a)
            return a
        with patch.object(main_module, "create_financial_analysis_agent", factory):
            assert main_module.financial_analysis_agent_tool("one") == "answer:one"
            main_module.financial_analysis_agent_tool("two")
        assert created[0] is not created[1]
        assert created[1].messages == ["two"]
    def test_request_path_does_not_touch_module_singletons(self, main_module):
        import budget_agent as b
        import financial_analysis_agent as f
        b.budget_agent.messages.clear()
        f.financial_analysis_agent.messages.clear()
        with patch.object(main_module, "create_budget_agent", _FakeAgent), patch.object(
            main_module, "create_financial_analysis_agent", _FakeAgent
        ):
            main_module.budget_agent_tool("q")
            main_module.financial_analysis_agent_tool("q")
        assert b.budget_agent.messages == []
        assert f.financial_analysis_agent.messages == []
    def test_concurrent_calls_do_not_share_messages(self, main_module):
        created = []
        def factory():
            a = _FakeAgent()
            created.append(a)
            return a
        async def run():
            with patch.object(main_module, "create_budget_agent", factory), patch.object(
                main_module, "create_financial_analysis_agent", factory
            ):
                await asyncio.gather(
                    *[
                        asyncio.to_thread(
                            main_module.budget_agent_tool
                            if i % 2
                            else main_module.financial_analysis_agent_tool,
                            f"user-{i}",
                        )
                        for i in range(10)
                    ]
                )
        asyncio.run(run())
        assert len(created) == 10
        assert len({id(a) for a in created}) == 10
        assert all(len(a.messages) == 1 for a in created)
        assert sorted(a.messages[0] for a in created) == sorted(f"user-{i}" for i in range(10))
class TestErrorPaths:
    def test_budget_tool_error_is_generic(self, main_module, caplog):
        agent = MagicMock()
        agent.structured_output.side_effect = RuntimeError(SECRET)
        with patch.object(main_module, "create_budget_agent", return_value=agent):
            with caplog.at_level("ERROR"):
                result = main_module.budget_agent_tool("q")
        assert isinstance(result, FinancialReport)
        assert result.monthly_income == 0.0 and result.financial_health_score == 1
        assert result.recommendations == [main_module.BUDGET_ERROR_MESSAGE]
        assert SECRET not in result.model_dump_json()
        assert SECRET in caplog.text  # full error is logged
    def test_financial_tool_error_is_generic(self, main_module, caplog):
        agent = MagicMock(side_effect=RuntimeError(SECRET))
        with patch.object(main_module, "create_financial_analysis_agent", return_value=agent):
            with caplog.at_level("ERROR"):
                result = main_module.financial_analysis_agent_tool("q")
        assert result == main_module.FINANCIAL_ERROR_MESSAGE
        assert SECRET not in result
        assert SECRET in caplog.text
    def test_factory_failure_is_also_handled(self, main_module):
        with patch.object(main_module, "create_budget_agent", side_effect=RuntimeError(SECRET)):
            result = main_module.budget_agent_tool("q")
        assert SECRET not in result.model_dump_json()
class TestOrchestratorIsolation:
    def test_per_request_agents_are_distinct(self):
        with patch("request_factory.Agent") as agent_cls:
            agent_cls.side_effect = lambda **kw: MagicMock()
            with patch("request_factory._get_bedrock_model", return_value=MagicMock()):
                a = request_factory._create_per_request_agent("p")
                b = request_factory._create_per_request_agent("p")
        assert a is not b
