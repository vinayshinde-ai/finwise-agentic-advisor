"""Tests for per-user customer data tools (AgentCore Gateway over MCP)."""

import base64
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import customer_data
from customer_data import (
    CUSTOMER_DATA_NOT_FOUND,
    CUSTOMER_DATA_UNAVAILABLE,
    CallerIdentity,
    build_customer_tools,
    identity_from_authorization,
)


def _jwt(claims: dict) -> str:
    def enc(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.signature"


# ---------------------------------------------------------------------------
# identity_from_authorization
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_identity_uses_username_claim():
    token = _jwt({"username": "alice", "sub": "uuid-1"})
    identity = identity_from_authorization(f"Bearer {token}")
    assert identity == CallerIdentity(customer_id="alice", access_token=token)


@pytest.mark.unit
def test_identity_falls_back_to_sub():
    identity = identity_from_authorization("Bearer " + _jwt({"sub": "uuid-2"}))
    assert identity.customer_id == "uuid-2"


@pytest.mark.unit
@pytest.mark.parametrize(
    "header",
    [None, "", "Basic abc", "Bearer", "Bearer not-a-jwt", "Bearer a.%%%.c", "Bearer " + _jwt({"scope": "x"})],
)
def test_identity_rejects_bad_headers(header):
    assert identity_from_authorization(header) is None


# ---------------------------------------------------------------------------
# build_customer_tools
# ---------------------------------------------------------------------------
IDENTITY = CallerIdentity(customer_id="alice", access_token="tok-alice")


@pytest.mark.unit
def test_no_tools_without_gateway_url(monkeypatch):
    monkeypatch.delenv("GATEWAY_URL", raising=False)
    assert build_customer_tools(IDENTITY) == []


@pytest.mark.unit
def test_no_tools_without_identity(monkeypatch):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.example/mcp")
    assert build_customer_tools(None) == []


def _fake_mcp(result):
    client = MagicMock()
    client.__enter__.return_value = client
    client.call_tool_sync.return_value = result
    return client


def _call(tool_fn):
    fn = getattr(tool_fn, "original_function", None) or tool_fn
    return fn()


@pytest.mark.unit
def test_tools_send_only_the_verified_customer_id(monkeypatch):
    """Isolation: the tools take no arguments and always pass the bound identity."""
    monkeypatch.setenv("GATEWAY_URL", "https://gw.example/mcp")
    client = _fake_mcp({"status": "success", "content": [{"text": json.dumps({"customer_id": "alice"})}]})
    with patch("strands.tools.mcp.MCPClient", return_value=client) as mcp_cls:
        profile_tool, portfolio_tool = build_customer_tools(IDENTITY)
        _call(profile_tool)
        _call(portfolio_tool)

    names = [c.kwargs["name"] for c in client.call_tool_sync.call_args_list]
    args = [c.kwargs["arguments"] for c in client.call_tool_sync.call_args_list]
    assert names == ["customer-data___get_customer_profile", "customer-data___get_portfolio"]
    assert args == [{"customer_id": "alice"}, {"customer_id": "alice"}]
    assert mcp_cls.call_count == 2


@pytest.mark.unit
def test_gateway_receives_the_users_bearer_token(monkeypatch):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.example/mcp")
    captured = {}

    def fake_transport(url, headers=None, timeout=None):
        captured.update(url=url, headers=headers)
        return MagicMock()

    def fake_client(factory):
        factory()
        return _fake_mcp({"status": "success", "content": [{"text": "{}"}]})

    with patch("mcp.client.streamable_http.streamablehttp_client", side_effect=fake_transport), patch(
        "strands.tools.mcp.MCPClient", side_effect=fake_client
    ):
        _call(build_customer_tools(IDENTITY)[0])

    assert captured["url"] == "https://gw.example/mcp"
    assert captured["headers"] == {"Authorization": "Bearer tok-alice"}


@pytest.mark.unit
@pytest.mark.parametrize(
    "result,expected",
    [
        ({"status": "error", "content": [{"text": "boom"}]}, CUSTOMER_DATA_UNAVAILABLE),
        ({"status": "success", "content": []}, CUSTOMER_DATA_UNAVAILABLE),
        ({"status": "success", "content": [{"text": '{"error": "no customer record found"}'}]}, CUSTOMER_DATA_NOT_FOUND),
        ({"status": "success", "content": [{"text": '{"error": "invalid customer_id"}'}]}, CUSTOMER_DATA_UNAVAILABLE),
    ],
)
def test_error_results_return_friendly_messages(monkeypatch, result, expected):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.example/mcp")
    with patch("strands.tools.mcp.MCPClient", return_value=_fake_mcp(result)):
        assert _call(build_customer_tools(IDENTITY)[0]) == expected


@pytest.mark.unit
def test_connection_failure_returns_unavailable(monkeypatch):
    monkeypatch.setenv("GATEWAY_URL", "https://gw.example/mcp")
    client = MagicMock()
    client.__enter__.side_effect = RuntimeError("connection refused")
    with patch("strands.tools.mcp.MCPClient", return_value=client):
        assert _call(build_customer_tools(IDENTITY)[1]) == CUSTOMER_DATA_UNAVAILABLE


# ---------------------------------------------------------------------------
# main._caller_identity
# ---------------------------------------------------------------------------
@pytest.mark.unit
def test_caller_identity_reads_forwarded_authorization_header():
    from main import _caller_identity

    token = _jwt({"username": "bob"})
    context = SimpleNamespace(request_headers={"authorization": f"Bearer {token}"})
    assert _caller_identity(context).customer_id == "bob"
    assert _caller_identity(None) is None
    assert _caller_identity(SimpleNamespace(request_headers=None)) is None


# ---------------------------------------------------------------------------
# request_factory: verified identity replaces client-supplied actor_id
# ---------------------------------------------------------------------------
@pytest.mark.unit
async def test_verified_identity_overrides_actor_id_for_memory(monkeypatch):
    import request_factory

    monkeypatch.setenv("GATEWAY_URL", "https://gw.example/mcp")
    seen = {}

    async def fake_query(memory_id, message, actor_id):
        seen["query_actor"] = actor_id
        return None

    def fake_store(memory_id, actor_id, session_id, message, response):
        seen["store_actor"] = actor_id

    async def fake_history(memory_id, actor_id, session_id):
        seen["history_actor"] = actor_id
        return []

    agent = MagicMock()

    async def stream(_msg):
        yield {"data": "ok"}

    agent.stream_async = stream
    with patch.object(request_factory, "_query_memory", fake_query), patch.object(
        request_factory, "_load_session_history", fake_history
    ), patch.object(request_factory, "_store_memory_event", fake_store), patch.object(
        request_factory, "_create_per_request_agent", return_value=agent
    ) as create:
        chunks = [
            c
            async for c in request_factory.create_request_context(
                "show my portfolio", "spoofed-user", "session-1", "mem-1", identity=IDENTITY
            )
        ]

    assert chunks == ["ok"]
    assert seen == {"query_actor": "alice", "history_actor": "alice", "store_actor": "alice"}
    prompt, tools, _history = create.call_args.args
    assert "customer_portfolio_tool" in prompt
    assert len(tools) == 2


# ---------------------------------------------------------------------------
# Lambda handler behind the Gateway
# ---------------------------------------------------------------------------
HANDLER_PATH = Path(__file__).resolve().parent.parent / "infra" / "lambda" / "customer_tools" / "handler.py"


@pytest.fixture
def handler_module(monkeypatch):
    monkeypatch.setenv("CUSTOMER_TABLE_NAME", "finwise-customers")
    table = MagicMock()
    with patch("boto3.resource") as resource:
        resource.return_value.Table.return_value = table
        spec = importlib.util.spec_from_file_location("customer_tools_handler", HANDLER_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    sys.modules.pop("customer_tools_handler", None)
    return module, table


def _ctx(tool):
    return SimpleNamespace(client_context=SimpleNamespace(custom={"bedrockAgentCoreToolName": f"customer-data___{tool}"}))


ITEM = {
    "customer_id": "alice",
    "name": "Alice",
    "risk_profile": "moderate",
    "monthly_income": 8500,
    "holdings": [{"symbol": "VTI", "shares": 10}],
    "cash_balance": 1200,
    "internal_notes": "never returned",
}


@pytest.mark.unit
def test_handler_returns_only_profile_fields(handler_module):
    module, table = handler_module
    table.get_item.return_value = {"Item": ITEM}
    out = module.handler({"customer_id": "alice"}, _ctx("get_customer_profile"))
    assert out["name"] == "Alice" and out["risk_profile"] == "moderate"
    assert "holdings" not in out and "internal_notes" not in out
    table.get_item.assert_called_once_with(Key={"customer_id": "alice"})


@pytest.mark.unit
def test_handler_returns_only_portfolio_fields(handler_module):
    module, table = handler_module
    table.get_item.return_value = {"Item": ITEM}
    out = module.handler({"customer_id": "alice"}, _ctx("get_portfolio"))
    assert out["holdings"] == [{"symbol": "VTI", "shares": 10}]
    assert "monthly_income" not in out and "internal_notes" not in out


@pytest.mark.unit
@pytest.mark.parametrize(
    "event,tool,error",
    [
        ({"customer_id": "alice"}, "delete_everything", "unknown tool"),
        ({"customer_id": "../etc"}, "get_portfolio", "invalid customer_id"),
        ({}, "get_portfolio", "invalid customer_id"),
    ],
)
def test_handler_rejects_bad_requests(handler_module, event, tool, error):
    module, table = handler_module
    out = module.handler(event, _ctx(tool))
    assert error in out["error"]
    table.get_item.assert_not_called()


@pytest.mark.unit
def test_handler_reports_missing_customer(handler_module):
    module, table = handler_module
    table.get_item.return_value = {}
    assert module.handler({"customer_id": "nobody"}, _ctx("get_portfolio")) == {"error": "no customer record found"}
