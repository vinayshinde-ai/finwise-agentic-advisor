"""Tests for the caller identity taken from the runtime-validated access token."""

import base64
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from caller_identity import CallerIdentity, identity_from_authorization


def _jwt(claims: dict) -> str:
    def enc(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.signature"


@pytest.mark.unit
def test_identity_uses_username_claim():
    identity = identity_from_authorization("Bearer " + _jwt({"username": "alice", "sub": "uuid-1"}))
    assert identity == CallerIdentity(customer_id="alice")


@pytest.mark.unit
def test_identity_falls_back_to_sub():
    assert identity_from_authorization("Bearer " + _jwt({"sub": "uuid-2"})).customer_id == "uuid-2"


@pytest.mark.unit
@pytest.mark.parametrize(
    "header",
    [None, "", "Basic abc", "Bearer", "Bearer not-a-jwt", "Bearer a.%%%.c", "Bearer " + _jwt({"scope": "x"})],
)
def test_identity_rejects_bad_headers(header):
    assert identity_from_authorization(header) is None


@pytest.mark.unit
def test_caller_identity_reads_forwarded_authorization_header():
    from main import _caller_identity

    context = SimpleNamespace(request_headers={"authorization": "Bearer " + _jwt({"username": "bob"})})
    assert _caller_identity(context).customer_id == "bob"
    assert _caller_identity(None) is None
    assert _caller_identity(SimpleNamespace(request_headers=None)) is None


@pytest.mark.unit
async def test_verified_identity_overrides_actor_id_for_memory():
    """Memory is keyed to the verified user, never the client-supplied actor_id."""
    import request_factory

    seen = {}

    async def fake_query(memory_id, message, actor_id):
        seen["query_actor"] = actor_id
        return None

    async def fake_history(memory_id, actor_id, session_id):
        seen["history_actor"] = actor_id
        return []

    def fake_store(memory_id, actor_id, session_id, message, response):
        seen["store_actor"] = actor_id

    agent = MagicMock()

    async def stream(_msg):
        yield {"data": "ok"}

    agent.stream_async = stream
    with patch.object(request_factory, "_query_memory", fake_query), patch.object(
        request_factory, "_load_session_history", fake_history
    ), patch.object(request_factory, "_store_memory_event", fake_store), patch.object(
        request_factory, "_create_per_request_agent", return_value=agent
    ):
        chunks = [
            c
            async for c in request_factory.create_request_context(
                "hello", "spoofed-user", "session-1", "mem-1", identity=CallerIdentity("alice")
            )
        ]

    assert chunks == ["ok"]
    assert seen == {"query_actor": "alice", "history_actor": "alice", "store_actor": "alice"}
