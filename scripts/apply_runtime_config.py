#!/usr/bin/env python3
"""Apply runtime settings that the AgentCore starter toolkit does not manage.

Run after ``deploy.sh`` launches the runtime (deploy.sh calls this). It reads
the live runtime configuration and re-submits it with:

* ``requestHeaderConfiguration``: forward the ``Authorization`` header so the
  agent can identify the signed-in user and call the Gateway with their token.
* ``networkConfiguration``: VPC mode when ``RUNTIME_SUBNET_IDS`` and
  ``RUNTIME_SECURITY_GROUP_IDS`` are set (from .platform.env), otherwise the
  current network mode is kept.

Everything else (container image, role, authorizer, environment variables) is
copied from the live runtime unchanged. The update is skipped when nothing
differs.

Usage:
    python scripts/apply_runtime_config.py --runtime-id <agent-runtime-id>
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import boto3

REGION = "us-east-1"
HEADER_ALLOWLIST = ["Authorization"]
COPIED_FIELDS = (
    "agentRuntimeArtifact",
    "roleArn",
    "description",
    "authorizerConfiguration",
    "protocolConfiguration",
    "environmentVariables",
    "lifecycleConfiguration",
)


def _csv_env(name: str) -> list[str]:
    return [v.strip() for v in (os.environ.get(name) or "").split(",") if v.strip()]


def desired_network(current: dict) -> dict:
    """Return the network configuration to apply (VPC when subnets/SGs are provided)."""
    subnets = _csv_env("RUNTIME_SUBNET_IDS")
    groups = _csv_env("RUNTIME_SECURITY_GROUP_IDS")
    if subnets and groups:
        return {"networkMode": "VPC", "networkModeConfig": {"subnets": subnets, "securityGroups": groups}}
    return current or {"networkMode": "PUBLIC"}


def build_update(runtime: dict) -> dict:
    """Build UpdateAgentRuntime arguments from a GetAgentRuntime response."""
    update = {k: runtime[k] for k in COPIED_FIELDS if runtime.get(k) is not None}
    update["agentRuntimeId"] = runtime["agentRuntimeId"]
    update["networkConfiguration"] = desired_network(runtime.get("networkConfiguration"))
    update["requestHeaderConfiguration"] = {"requestHeaderAllowlist": HEADER_ALLOWLIST}
    return update


def needs_update(runtime: dict, update: dict) -> bool:
    current_headers = (runtime.get("requestHeaderConfiguration") or {}).get("requestHeaderAllowlist") or []
    current_net = runtime.get("networkConfiguration") or {}
    want_net = update["networkConfiguration"]
    same_net = current_net.get("networkMode") == want_net.get("networkMode") and sorted(
        (current_net.get("networkModeConfig") or {}).get("subnets") or []
    ) == sorted((want_net.get("networkModeConfig") or {}).get("subnets") or [])
    same_sg = sorted((current_net.get("networkModeConfig") or {}).get("securityGroups") or []) == sorted(
        (want_net.get("networkModeConfig") or {}).get("securityGroups") or []
    )
    return not (sorted(h.lower() for h in current_headers) == [h.lower() for h in HEADER_ALLOWLIST] and same_net and same_sg)


def wait_ready(client, runtime_id: str, timeout_s: int = 600) -> str:
    deadline = time.time() + timeout_s
    status = "UNKNOWN"
    while time.time() < deadline:
        status = client.get_agent_runtime(agentRuntimeId=runtime_id)["status"]
        if status in ("READY", "CREATE_FAILED", "UPDATE_FAILED"):
            return status
        time.sleep(10)
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runtime-id", required=True)
    args = parser.parse_args()

    client = boto3.client("bedrock-agentcore-control", region_name=REGION)
    print(f"Waiting for runtime {args.runtime_id} to be READY before updating...")
    status = wait_ready(client, args.runtime_id)
    if status != "READY":
        print(f"❌ Runtime status is {status}; not applying settings.")
        return 1

    runtime = client.get_agent_runtime(agentRuntimeId=args.runtime_id)
    update = build_update(runtime)
    if not needs_update(runtime, update):
        print("✓ Runtime already has the header allowlist and network settings")
        return 0

    client.update_agent_runtime(**update)
    mode = update["networkConfiguration"]["networkMode"]
    print(f"  Applied: header allowlist {HEADER_ALLOWLIST}, network mode {mode}. Waiting for READY...")
    status = wait_ready(client, args.runtime_id)
    if status != "READY":
        print(f"❌ Runtime update ended in status {status}")
        return 1
    print("✓ Runtime settings applied")
    return 0


if __name__ == "__main__":
    sys.exit(main())
