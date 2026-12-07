"""Identity of the signed-in caller.

AgentCore Runtime validates the caller's Cognito access token (custom JWT
authorizer) before a request reaches this code and forwards the
``Authorization`` header (runtime request-header allowlist). The username in
that token keys the user's AgentCore Memory, so memory never depends on the
``actor_id`` the client sends.
"""

import base64
import json
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class CallerIdentity:
    """Identity of the signed-in caller, taken from a runtime-validated access token."""

    customer_id: str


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
    return CallerIdentity(customer_id=customer_id)
