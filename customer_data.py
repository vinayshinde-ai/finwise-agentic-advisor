"""Customer data tools backed by the AgentCore Gateway (MCP).

The Gateway exposes ``get_customer_profile`` and ``get_portfolio`` as MCP tools
over a DynamoDB table. This module builds per-request Strands tools that call
them for the signed-in user only:

* The customer id comes from the caller's access token, which AgentCore Runtime
  has already validated (custom JWT authorizer) before the request reaches this
  code. The model never chooses whose data is read: the tools take no
  arguments and the id is bound when the tools are created.
* The same access token is forwarded to the Gateway, which validates it again
  against the Cognito user pool.
"""

import base64
import json
import logging
import os
import uuid
from dataclasses import dataclass
from typing import Optional

from strands import tool

logger = logging.getLogger(__name__)

CUSTOMER_TARGET_NAME = "customer-data"
CUSTOMER_DATA_UNAVAILABLE = "⚠ Customer account data is temporarily unavailable. Please try again shortly."
CUSTOMER_DATA_NOT_FOUND = "🔍 No account record was found for this user."


@dataclass(frozen=True)
class CallerIdentity:
    """Identity of the signed-in caller, taken from a runtime-validated access token."""

    customer_id: str
    access_token: str


def _decode_jwt_claims(token: str) -> Optional[dict]:
    """Decode JWT claims without verifying the signature.

    Only call this on tokens AgentCore Runtime has already validated.
    """
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return claims if isinstance(claims, dict) else None
    except (IndexError, ValueError, TypeError):
        return None


def identity_from_authorization(authorization: Optional[str]) -> Optional[CallerIdentity]:
    """Build a CallerIdentity from an ``Authorization: Bearer <jwt>`` header value."""
    if not authorization or not isinstance(authorization, str):
        return None
    scheme, _, token = authorization.strip().partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    claims = _decode_jwt_claims(token.strip())
    if not claims:
        return None
    customer_id = claims.get("username") or claims.get("cognito:username") or claims.get("sub")
    if not isinstance(customer_id, str) or not customer_id:
        return None
    return CallerIdentity(customer_id=customer_id, access_token=token.strip())


def _gateway_url() -> str:
    return (os.environ.get("GATEWAY_URL") or "").strip()


def _result_text(result) -> str:
    """Extract text content from an MCP tool result."""
    parts = []
    for item in (result or {}).get("content") or []:
        text = item.get("text") if isinstance(item, dict) else None
        if text:
            parts.append(text)
    return "\n".join(parts)


def _call_gateway_tool(identity: CallerIdentity, tool_name: str) -> str:
    """Call one Gateway MCP tool for the caller and return its text output."""
    # Imported lazily so environments without the Gateway configured do not load MCP.
    from mcp.client.streamable_http import streamablehttp_client
    from strands.tools.mcp import MCPClient

    url = _gateway_url()
    headers = {"Authorization": f"Bearer {identity.access_token}"}
    client = MCPClient(lambda: streamablehttp_client(url, headers=headers, timeout=15))
    try:
        with client:
            result = client.call_tool_sync(
                tool_use_id=str(uuid.uuid4()),
                name=f"{CUSTOMER_TARGET_NAME}___{tool_name}",
                arguments={"customer_id": identity.customer_id},
            )
    except Exception as exc:  # network, auth or protocol failure
        logger.error("Gateway tool %s failed: %s", tool_name, type(exc).__name__)
        return CUSTOMER_DATA_UNAVAILABLE

    text = _result_text(result)
    if result.get("status") == "error" or not text:
        logger.warning("Gateway tool %s returned an error result", tool_name)
        return CUSTOMER_DATA_UNAVAILABLE
    try:
        body = json.loads(text)
    except ValueError:
        return text
    if isinstance(body, dict) and body.get("error"):
        if "no customer record" in str(body["error"]):
            return CUSTOMER_DATA_NOT_FOUND
        return CUSTOMER_DATA_UNAVAILABLE
    return json.dumps(body)


def build_customer_tools(identity: Optional[CallerIdentity]) -> list:
    """Return per-request customer tools bound to the caller, or [] when unavailable."""
    if identity is None or not _gateway_url():
        return []

    @tool
    def customer_profile_tool() -> str:
        """Get the signed-in customer's own profile: name, risk profile, monthly income, financial goals and business type. Use for personalized advice."""
        return _call_gateway_tool(identity, "get_customer_profile")

    @tool
    def customer_portfolio_tool() -> str:
        """Get the signed-in customer's own portfolio: current holdings, cash balance and last review date. Use when the user asks about 'my portfolio' or 'my investments'."""
        return _call_gateway_tool(identity, "get_portfolio")

    return [customer_profile_tool, customer_portfolio_tool]
