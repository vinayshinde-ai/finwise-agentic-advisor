#!/usr/bin/env python3
"""Evaluate knowledge_base_tool against knowledge_base_docs/evaluation_set.json.

Usage:
    KNOWLEDGE_BASE_ID=... python scripts/evaluate_knowledge_base.py
    python scripts/evaluate_knowledge_base.py --eval-set path.json --output results.json

For each question the script calls ``knowledge_base_tool`` (which needs AWS access and
KNOWLEDGE_BASE_ID when run for real), extracts the citations, and computes:

* accuracy_percent: share of ALL questions that behaved as expected. An in-corpus
  question is correct when its citations include ``expected_source``. An
  out-of-corpus question is correct when the tool returned a fallback message.
* citation_rate_percent: share of ANSWERED questions (non-fallback responses) that
  include at least one citation.

Results are printed and written to ``evaluation_results.json``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EVAL_SET = REPO_ROOT / "knowledge_base_docs" / "evaluation_set.json"
DEFAULT_OUTPUT = REPO_ROOT / "evaluation_results.json"

_CITATION_RE = re.compile(r"^Source: (?P<name>.+?) \((?P<uri>[^()]*)\)\s*$", re.MULTILINE)


def extract_citations(answer: str) -> list[str]:
    """Return document names cited in a knowledge_base_tool response."""
    return [m.group("name") for m in _CITATION_RE.finditer(answer or "")]


def _percent(numerator: int, denominator: int) -> float:
    return round(100.0 * numerator / denominator, 2) if denominator else 0.0


def compute_metrics(results: list[dict]) -> dict:
    """Compute accuracy and citation rate from result dicts.

    Each result needs boolean keys ``matched``, ``answered`` and ``has_citation``.
    """
    total = len(results)
    matched = sum(1 for r in results if r["matched"])
    answered = [r for r in results if r["answered"]]
    cited = sum(1 for r in answered if r["has_citation"])
    return {
        "accuracy_percent": _percent(matched, total),
        "citation_rate_percent": _percent(cited, len(answered)),
        "total_questions": total,
    }


def load_evaluation_set(path: Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def evaluate(entries: list[dict], ask: Callable[[str], str], fallbacks: set[str]) -> dict:
    """Run every question through ``ask`` and return the full report."""
    results = []
    for entry in entries:
        answer = ask(entry["question"])
        citations = extract_citations(answer)
        answered = answer not in fallbacks
        if entry.get("out_of_corpus"):
            matched = not answered
        else:
            matched = entry.get("expected_source") in citations
        results.append(
            {
                "question": entry["question"],
                "expected_source": entry.get("expected_source"),
                "out_of_corpus": bool(entry.get("out_of_corpus")),
                "citations": citations,
                "answered": answered,
                "has_citation": bool(citations),
                "matched": matched,
            }
        )
    return {**compute_metrics(results), "results": results}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--eval-set", type=Path, default=DEFAULT_EVAL_SET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser


def main(argv: list[str] | None = None, ask: Callable[[str], str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    sys.path.insert(0, str(REPO_ROOT))
    import knowledge_base

    fallbacks = {
        knowledge_base._FALLBACK_EMPTY_QUERY,
        knowledge_base._FALLBACK_NOT_CONFIGURED,
        knowledge_base._FALLBACK_LOW_RELEVANCE,
        knowledge_base._FALLBACK_ERROR,
    }
    if ask is None:
        ask = knowledge_base.knowledge_base_tool

    report = evaluate(load_evaluation_set(args.eval_set), ask, fallbacks)
    print(f"Accuracy: {report['accuracy_percent']:.2f}%")
    print(f"Citation rate: {report['citation_rate_percent']:.2f}%")
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Results written to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
