#!/usr/bin/env python3
"""Seed synthetic customer records and a second demo user.

* Creates (once) a second Cognito user, ``finwise-demo-2``, so per-user data
  isolation can be demonstrated. Its password is stored in Secrets Manager
  (``finwise-demo-user-2-credentials``) and never printed.
* Writes one synthetic customer record per demo user to the customer table,
  keyed by the Cognito username (the ``username`` claim of the access token).

All data is synthetic. Re-running is safe (records are overwritten, the user
is created only if missing).

Usage:
    python scripts/seed_customers.py
"""

from __future__ import annotations

import json
import secrets
import string
import sys
from decimal import Decimal
from pathlib import Path

import boto3

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))
from utils.agentcore_utils import retrieve_credentials_from_secrets_manager  # noqa: E402

REGION = "us-east-1"
SECOND_USER = "finwise-demo-2"
SECOND_USER_SECRET = "finwise-demo-user-2-credentials"


def read_kv(path: Path, key: str) -> str:
    for line in path.read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"❌ {key} not found in {path}")


def generate_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits + "!#%*+-=?"
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(length))
        if (
            any(c.islower() for c in pwd)
            and any(c.isupper() for c in pwd)
            and any(c.isdigit() for c in pwd)
            and any(c in "!#%*+-=?" for c in pwd)
        ):
            return pwd


def ensure_second_user(pool_id: str) -> str:
    cognito = boto3.client("cognito-idp", region_name=REGION)
    sm = boto3.client("secretsmanager", region_name=REGION)
    try:
        cognito.admin_get_user(UserPoolId=pool_id, Username=SECOND_USER)
        print(f"✓ Cognito user {SECOND_USER} already exists")
        return SECOND_USER
    except cognito.exceptions.UserNotFoundException:
        pass

    password = generate_password()
    cognito.admin_create_user(UserPoolId=pool_id, Username=SECOND_USER, MessageAction="SUPPRESS")
    cognito.admin_set_user_password(UserPoolId=pool_id, Username=SECOND_USER, Password=password, Permanent=True)
    secret = json.dumps({"username": SECOND_USER, "password": password, "pool_id": pool_id})
    try:
        sm.create_secret(Name=SECOND_USER_SECRET, SecretString=secret, Description="FinWise second demo user")
    except sm.exceptions.ResourceExistsException:
        sm.put_secret_value(SecretId=SECOND_USER_SECRET, SecretString=secret)
    print(f"✓ Created Cognito user {SECOND_USER}; password stored in Secrets Manager ({SECOND_USER_SECRET})")
    return SECOND_USER


def customer_records(primary: str, second: str) -> list[dict]:
    return [
        {
            "customer_id": primary,
            "name": "Priya Sharma (synthetic)",
            "business_type": "Independent IT consulting LLC",
            "risk_profile": "moderate",
            "monthly_income": Decimal("8500"),
            "financial_goals": ["Build a 6-month emergency fund", "Retire at 60", "Buy office space in 5 years"],
            "holdings": [
                {"symbol": "VTI", "shares": Decimal("40")},
                {"symbol": "BND", "shares": Decimal("25")},
                {"symbol": "NVDA", "shares": Decimal("5")},
            ],
            "cash_balance": Decimal("12000"),
            "last_review_date": "2026-09-15",
            "internal_notes": "Synthetic record. Never returned by the tools.",
        },
        {
            "customer_id": second,
            "name": "Daniel Ortiz (synthetic)",
            "business_type": "Family-owned bakery",
            "risk_profile": "conservative",
            "monthly_income": Decimal("5200"),
            "financial_goals": ["Pay off equipment loan", "Save for a second location"],
            "holdings": [
                {"symbol": "BND", "shares": Decimal("60")},
                {"symbol": "VTIP", "shares": Decimal("30")},
            ],
            "cash_balance": Decimal("25000"),
            "last_review_date": "2026-10-02",
            "internal_notes": "Synthetic record. Never returned by the tools.",
        },
    ]


def main() -> int:
    table_name = read_kv(PROJECT_DIR / ".platform.env", "CUSTOMER_TABLE_NAME")
    pool_id = read_kv(PROJECT_DIR / "frontend" / ".env.local", "NEXT_PUBLIC_COGNITO_USER_POOL_ID")
    primary = retrieve_credentials_from_secrets_manager()["username"]
    second = ensure_second_user(pool_id)

    table = boto3.resource("dynamodb", region_name=REGION).Table(table_name)
    for record in customer_records(primary, second):
        table.put_item(Item=record)
        print(f"✓ Seeded customer record for {record['customer_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
