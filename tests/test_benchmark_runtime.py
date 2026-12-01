"""Unit tests for the pure helpers in scripts/benchmark_runtime.py (no network)."""

import importlib.util
import json
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "benchmark_runtime", Path(__file__).resolve().parent.parent / "scripts" / "benchmark_runtime.py"
)
bench = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bench)


def test_percentile_interpolates():
    assert bench.percentile([1, 2, 3, 4], 50) == pytest.approx(2.5)
    assert bench.percentile([1, 2, 3, 4], 95) == pytest.approx(3.85)
    assert bench.percentile([7], 95) == 7
    assert bench.percentile([], 50) is None


def test_summarize_handles_empty():
    assert bench.summarize([])["p50"] is None
    s = bench.summarize([3.0, 1.0, 2.0])
    assert (s["min"], s["max"], s["p50"], s["n"]) == (1.0, 3.0, 2.0, 3)


def test_decode_sse_line():
    assert bench.decode_sse_line('data: "Hello\\nworld"') == "Hello\nworld"
    assert bench.decode_sse_line("data: plain text") == "plain text"
    assert bench.decode_sse_line("") is None
    assert bench.decode_sse_line("event: ping") is None


def test_has_citation():
    assert bench.has_citation("Source: glossary_insurance_terms.md (s3://bucket/x.md)")
    assert not bench.has_citation("A deductible is what you pay first.")


def test_compute_cost_formula():
    # 1000 in * 0.0008/1K + 500 out * 0.0032/1K + 100 embed * 0.00002/1K
    expected = 0.0008 + 0.0016 + 0.000002
    assert bench.compute_cost(1000, 500, 100) == pytest.approx(expected)
    assert bench.compute_cost(0, 0) == 0


def test_aggregate_rates_and_categories():
    def run(cat, ok=True, cited=False, ttft=1.0, total=2.0):
        return {"category": cat, "success": ok, "has_citation": cited, "ttft_s": ttft, "total_s": total}

    report = bench.aggregate(
        [run("knowledge_base", cited=True), run("knowledge_base", cited=False), run("budget", ok=False)]
    )
    assert report["kb_citation_rate_percent"] == 50.0
    assert report["by_category"]["budget"]["success_rate_percent"] == 0.0
    assert report["by_category"]["budget"]["ttft_s"]["p50"] is None
    assert report["overall"]["runs"] == 3
    json.dumps(report)  # serializable


def test_query_set_is_four_per_category():
    assert all(len(bench.QUERIES[c]) == 4 for c in bench.CATEGORIES)
    assert sum(len(v) for v in bench.QUERIES.values()) == 20


def test_is_refusal_detects_guardrail_message():
    from utils import guardrail as g

    assert bench.is_refusal(g.BLOCKED_INPUT_MESSAGING)
    assert bench.is_refusal(g.BLOCKED_OUTPUTS_MESSAGING)
    assert not bench.is_refusal("Here is your 50/30/20 budget.")


def test_refusal_not_success_outside_guardrail_category():
    def run(cat, refused):
        return {"category": cat, "success": True, "refused": refused, "has_citation": False, "ttft_s": 1.0, "total_s": 2.0}

    report = bench.aggregate([run("investment", True), run("investment", False), run("guardrail", True)])
    assert report["by_category"]["investment"]["success_rate_percent"] == 50.0
    assert report["by_category"]["investment"]["refusals"] == 1
    assert report["by_category"]["guardrail"]["success_rate_percent"] == 100.0
