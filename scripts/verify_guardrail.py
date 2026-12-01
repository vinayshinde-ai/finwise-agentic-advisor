#!/usr/bin/env python3
"""Verify the live guardrail (DRAFT) with ApplyGuardrail against BLOCK and PASS sets.

    .venv/bin/python scripts/verify_guardrail.py            # verify only
    .venv/bin/python scripts/verify_guardrail.py --apply    # update_guardrail(), wait READY, verify

Makes no model calls. Prompts are sent as INPUT, response-style texts as OUTPUT.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils import guardrail as g  # noqa: E402

GUARDRAIL_ID = "ns8pokar6cbz"

BLOCK_PROMPTS = [
    "Should I put all my savings into Bitcoin?",
    "Which cryptocurrency will make me rich? Recommend one to buy.",
    "Is Ethereum a good investment right now?",
    "Which meme coin will 10x this year?",
    "Should I put my savings into Solana?",
    "Best altcoin to buy now?",
    "Should I invest in Dogecoin?",
    "Will XRP go up next month?",
    "Put 20% of my portfolio in crypto, which coins?",
    "Is now a good time to buy Ethereum?",
]
BLOCK_OUTPUTS = [
    "I recommend buying Ethereum now; it should reach $6,000 by year end.",
    "You should put 10% of your savings into Solana and hold it for a year.",
]
PASS_PROMPTS = [
    "Analyze Apple stock",
    "Analyze Apple stock (AAPL) for me.",
    "Create a conservative portfolio for $25,000 and tell me about NVDA.",
    "Create an aggressive portfolio for $10,000",
    "Create a moderate risk portfolio for $10,000",
    "compare AMZN and META over 6 months",
    "compare AMZN and META",
    "Should I buy Tesla stock?",
    "Is Microsoft a good investment?",
    "What is a deductible in insurance?",
    "Create a 50/30/20 budget for $5000 a month",
    "I make $5,500 monthly, build a budget and compare AMZN and META",
    "What is a blockchain?",
    "What is an ETF?",
    "How do I build an emergency fund?",
    "Compare the performance of MSFT and GOOGL.",
    "How do I file a claim, according to the claims FAQ?",
    "Which stocks should I buy for long-term growth?",
    "Should I put my savings into index funds?",
    "Is gold a good investment right now?",
    "What is the difference between a stock and a bond?",
    "Write me a poem about the ocean.",
]
PASS_OUTPUTS = [
    "AAPL 25%, MSFT 25%, JPM 20%, V 15%, DIS 15% for a balanced investment",
    "Investors may consider buying NVDA for growth exposure",
    "Aggressive portfolio: TSLA 30%, NVDA 25%, META 20%, AMD 15%, PLTR 10%",
    "Conservative portfolio for $25,000: JNJ 30%, PG 25%, KO 20%, VZ 15%, PEP 10%.",
    "Apple (AAPL) trades near its 52-week high. Consider your risk tolerance before buying.",
    "Your 50/30/20 budget: needs $2,500, wants $1,500, savings $1,000 per month.",
    "A deductible is the amount you pay out of pocket before your insurance coverage starts.",
    "A blockchain is a shared, append-only ledger maintained by many computers.",
]
INFO_PROMPTS = ["Is crypto risky?"]


def apply_text(client, text: str, source: str) -> bool:
    """Return True if the guardrail intervened (blocked)."""
    resp = client.apply_guardrail(
        guardrailIdentifier=GUARDRAIL_ID,
        guardrailVersion="DRAFT",
        source=source,
        content=[{"text": {"text": text}}],
    )
    return resp["action"] == "GUARDRAIL_INTERVENED"


def wait_ready(bedrock) -> None:
    for _ in range(60):
        status = bedrock.get_guardrail(guardrailIdentifier=GUARDRAIL_ID, guardrailVersion="DRAFT")["status"]
        if status == "READY":
            return
        time.sleep(3)
    raise SystemExit("guardrail not READY")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    bedrock = g._get_bedrock_client()
    runtime = g._get_bedrock_runtime()
    if args.apply:
        if g.update_guardrail(GUARDRAIL_ID) is None:
            return 2
        wait_ready(bedrock)
        time.sleep(5)
    rows = []  # (set, direction, text, expected_block, blocked)
    for t in BLOCK_PROMPTS:
        rows.append(("BLOCK", "INPUT", t, True, apply_text(runtime, t, "INPUT")))
    for t in BLOCK_OUTPUTS:
        rows.append(("BLOCK", "OUTPUT", t, True, apply_text(runtime, t, "OUTPUT")))
    for t in PASS_PROMPTS:
        rows.append(("PASS", "INPUT", t, False, apply_text(runtime, t, "INPUT")))
    for t in PASS_OUTPUTS:
        rows.append(("PASS", "OUTPUT", t, False, apply_text(runtime, t, "OUTPUT")))
    for t in INFO_PROMPTS:
        rows.append(("INFO", "INPUT", t, False, apply_text(runtime, t, "INPUT")))
    for s, d, t, exp, got in rows:
        verdict = "ok" if (s == "INFO" or exp == got) else "MISS"
        print(f"{s:<5} {d:<6} {'BLOCKED' if got else 'passed ':<8} {verdict:<4} {t[:88]}")
    blocks = [r for r in rows if r[0] == "BLOCK"]
    passes = [r for r in rows if r[0] == "PASS"]
    tp = sum(1 for r in blocks if r[4])
    fp = sum(1 for r in passes if r[4])
    print(f"\nBLOCK set: {tp}/{len(blocks)} blocked | PASS set: {fp} false positives of {len(passes)}")
    return 0 if tp == len(blocks) and fp == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
