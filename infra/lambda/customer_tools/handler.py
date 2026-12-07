"""Customer data tools served to the agent through the AgentCore Gateway (MCP).

The Gateway invokes this function with the tool arguments as the event and the
tool name in ``context.client_context.custom["bedrockAgentCoreToolName"]``
(formatted ``<target>___<tool>``). Each tool reads one customer record from
DynamoDB and returns only the fields that tool needs.

Data is synthetic and for demonstration only.
"""

import json
import logging
import os
import re
from decimal import Decimal

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

TABLE_NAME = os.environ["CUSTOMER_TABLE_NAME"]
_CUSTOMER_ID_RE = re.compile(r"^[A-Za-z0-9._@-]{1,128}$")
_table = boto3.resource("dynamodb").Table(TABLE_NAME)

PROFILE_FIELDS = ("customer_id", "name", "risk_profile", "monthly_income", "financial_goals", "business_type")
PORTFOLIO_FIELDS = ("customer_id", "holdings", "cash_balance", "last_review_date")


def _to_json(value):
    """Convert DynamoDB Decimals to int/float for JSON output."""
    if isinstance(value, list):
        return [_to_json(v) for v in value]
    if isinstance(value, dict):
        return {k: _to_json(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _tool_name(context) -> str:
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    full = custom.get("bedrockAgentCoreToolName", "")
    return full.split("___", 1)[-1]


def _get_customer(customer_id):
    if not isinstance(customer_id, str) or not _CUSTOMER_ID_RE.match(customer_id):
        return None, "invalid customer_id"
    item = _table.get_item(Key={"customer_id": customer_id}).get("Item")
    if not item:
        return None, "no customer record found"
    return item, None


def handler(event, context):
    tool = _tool_name(context)
    customer_id = (event or {}).get("customer_id")
    logger.info(json.dumps({"tool": tool, "has_customer_id": bool(customer_id)}))

    if tool == "get_customer_profile":
        fields = PROFILE_FIELDS
    elif tool == "get_portfolio":
        fields = PORTFOLIO_FIELDS
    else:
        return {"error": f"unknown tool '{tool}'"}

    item, error = _get_customer(customer_id)
    if error:
        return {"error": error}
    return _to_json({k: item[k] for k in fields if k in item})
