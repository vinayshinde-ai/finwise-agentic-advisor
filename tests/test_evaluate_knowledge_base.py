"""Tests for scripts/evaluate_knowledge_base.py and evaluation_set.json (tasks 7.1-7.4).

No AWS calls: the tool is replaced by a fixed mock ``ask`` function.
Property tests use the project's Hypothesis ``ci`` profile (100 examples) from conftest.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import evaluate_knowledge_base as ev  # noqa: E402
import knowledge_base  # noqa: E402

DOCS_DIR = REPO_ROOT / "knowledge_base_docs"
EVAL_SET = DOCS_DIR / "evaluation_set.json"


# ---------------------------------------------------------------------------
# Property 9 (task 7.3)
# ---------------------------------------------------------------------------
RESULTS = st.lists(
    st.fixed_dictionaries(
        {"matched": st.booleans(), "answered": st.booleans(), "has_citation": st.booleans()}
    ),
    max_size=60,
)


class TestMetricsProperty:
    @given(results=RESULTS)
    def test_metrics_match_reference(self, results: list[dict]) -> None:
        """Feature: knowledge-base, Property 9: metrics computed correctly from any result set.

        **Validates: Requirements 6.6, 6.7**
        """
        metrics = ev.compute_metrics(results)
        total = len(results)
        answered = [r for r in results if r["answered"]]
        expected_acc = 100.0 * sum(r["matched"] for r in results) / total if total else 0.0
        expected_cit = (
            100.0 * sum(r["has_citation"] for r in answered) / len(answered) if answered else 0.0
        )
        assert abs(metrics["accuracy_percent"] - expected_acc) <= 0.005 + 1e-9
        assert abs(metrics["citation_rate_percent"] - expected_cit) <= 0.005 + 1e-9
        assert metrics["total_questions"] == total
        assert 0.0 <= metrics["accuracy_percent"] <= 100.0
        assert 0.0 <= metrics["citation_rate_percent"] <= 100.0


# ---------------------------------------------------------------------------
# Evaluation set content (task 7.1 / 7.4)
# ---------------------------------------------------------------------------
class TestEvaluationSet:
    def test_size_and_out_of_corpus(self) -> None:
        entries = json.loads(EVAL_SET.read_text())
        assert len(entries) >= 20
        assert sum(1 for e in entries if e["out_of_corpus"]) >= 3

    def test_expected_sources_exist_in_corpus(self) -> None:
        entries = json.loads(EVAL_SET.read_text())
        corpus = {p.name for p in DOCS_DIR.iterdir() if p.name != "evaluation_set.json"}
        for e in entries:
            assert e["question"].strip()
            if e["out_of_corpus"]:
                assert e["expected_source"] is None
            else:
                assert e["expected_source"] in corpus


# ---------------------------------------------------------------------------
# Script behaviour (task 7.2 / 7.4)
# ---------------------------------------------------------------------------
def _answer(name: str) -> str:
    return f"Some passage.\nSource: {name} (s3://bucket/docs/{name})"


class TestScript:
    def test_extract_citations(self) -> None:
        text = _answer("a.md") + "\n\n" + _answer("b.md")
        assert ev.extract_citations(text) == ["a.md", "b.md"]
        assert ev.extract_citations(knowledge_base._FALLBACK_LOW_RELEVANCE) == []

    def test_main_prints_metrics_and_writes_results(self, tmp_path: Path, capsys) -> None:
        entries = [
            {"question": "q1", "expected_source": "a.md", "out_of_corpus": False},
            {"question": "q2", "expected_source": "b.md", "out_of_corpus": False},
            {"question": "q3", "expected_source": "c.md", "out_of_corpus": False},
            {"question": "q4", "expected_source": None, "out_of_corpus": True},
        ]
        eval_file = tmp_path / "set.json"
        eval_file.write_text(json.dumps(entries))
        output = tmp_path / "out.json"
        replies = {
            "q1": _answer("a.md"),                     # correct
            "q2": _answer("other.md"),                 # answered, wrong source
            "q3": knowledge_base._FALLBACK_LOW_RELEVANCE,  # missed
            "q4": knowledge_base._FALLBACK_LOW_RELEVANCE,  # correct fallback
        }
        code = ev.main(
            ["--eval-set", str(eval_file), "--output", str(output)], ask=replies.__getitem__
        )
        out = capsys.readouterr().out
        assert code == 0
        assert "Accuracy: 50.00%" in out  # q1 and q4 of 4
        assert "Citation rate: 100.00%" in out  # q1, q2 answered, both cited
        report = json.loads(output.read_text())
        assert report["accuracy_percent"] == 50.0
        assert report["citation_rate_percent"] == 100.0
        assert report["total_questions"] == 4
        assert {"question", "expected_source", "citations", "matched"} <= set(report["results"][0])
        assert [r["matched"] for r in report["results"]] == [True, False, False, True]
