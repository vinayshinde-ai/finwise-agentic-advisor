#!/usr/bin/env python3
"""Validate the knowledge base corpus for PII and start/monitor a Bedrock ingestion job.

Usage:
    python scripts/sync_knowledge_base.py --validate-only
    KNOWLEDGE_BASE_ID=... KNOWLEDGE_BASE_DATA_SOURCE_ID=... python scripts/sync_knowledge_base.py

Behaviour:
    1. Scans every corpus file in ``knowledge_base_docs/`` for PII patterns (email,
       phone, SSN-like, credit-card-like). Any match is printed and the script exits
       with status 1 BEFORE any AWS call is made.
    2. Starts a ``bedrock-agent`` ingestion job for the data source and polls until a
       terminal status (COMPLETE, FAILED, STOPPED).
    3. Prints scanned/indexed/failed counts. Exits 1 on FAILED/STOPPED or when any
       document failed, printing the failure reasons.

Corpus exclusions:
    ``evaluation_set.json`` lives in ``knowledge_base_docs/`` but is test data, not
    corpus content. It is excluded from the PII scan and MUST also be excluded when
    uploading to the Corpus_Bucket (see ``EXCLUDED_FILES`` / ``corpus_files``), e.g.
    ``aws s3 sync knowledge_base_docs/ s3://<bucket>/ --exclude evaluation_set.json``.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOCS_DIR = REPO_ROOT / "knowledge_base_docs"

# Files in the docs directory that are not part of the ingested corpus.
EXCLUDED_FILES = frozenset({"evaluation_set.json"})

TERMINAL_STATUSES = frozenset({"COMPLETE", "FAILED", "STOPPED"})

PII_PATTERNS: dict[str, re.Pattern] = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    "phone": re.compile(
        r"(?<![\d,.])(?:\+?\d{1,3}[\s.-])?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\d])"
    ),
    "ssn": re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"),
    "credit_card": re.compile(r"(?<![\d,.])(?:\d[ -]?){12,15}\d(?![\d,])"),
}


def scan_text(text: str) -> list[str]:
    """Return the names of PII pattern categories found in ``text``."""
    return [name for name, pattern in PII_PATTERNS.items() if pattern.search(text)]


def corpus_files(docs_dir: Path) -> list[Path]:
    """Return corpus files under ``docs_dir`` (recursive), excluding non-corpus files."""
    return sorted(
        p for p in Path(docs_dir).rglob("*") if p.is_file() and p.name not in EXCLUDED_FILES
        and not p.name.startswith(".")
    )


def scan_directory(docs_dir: Path) -> dict[Path, list[str]]:
    """Scan corpus files and return ``{file: [categories]}`` for files with matches."""
    findings: dict[Path, list[str]] = {}
    for path in corpus_files(docs_dir):
        text = path.read_text(encoding="utf-8", errors="replace")
        categories = scan_text(text)
        if categories:
            findings[path] = categories
    return findings


def run_pii_scan(docs_dir: Path) -> bool:
    """Print scan results. Returns True when the corpus is clean."""
    files = corpus_files(docs_dir)
    findings = scan_directory(docs_dir)
    for path, categories in findings.items():
        print(f"❌ PII pattern(s) {', '.join(categories)} found in {path}")
    if findings:
        print(f"❌ PII scan failed: {len(findings)} of {len(files)} file(s) matched.")
        return False
    print(f"✅ PII scan passed: {len(files)} file(s) checked, no matches.")
    return True


def _statistics(job: dict) -> dict:
    stats = job.get("statistics") or {}
    indexed = int(stats.get("numberOfNewDocumentsIndexed", 0)) + int(
        stats.get("numberOfModifiedDocumentsIndexed", 0)
    )
    return {
        "scanned": int(stats.get("numberOfDocumentsScanned", 0)),
        "indexed": indexed,
        "failed": int(stats.get("numberOfDocumentsFailed", 0)),
    }


def run_ingestion(
    client,
    knowledge_base_id: str,
    data_source_id: str,
    poll_interval: float = 5.0,
    timeout: float = 1800.0,
    sleep=time.sleep,
) -> int:
    """Start an ingestion job, wait for a terminal status, report. Returns exit code."""
    response = client.start_ingestion_job(
        knowledgeBaseId=knowledge_base_id, dataSourceId=data_source_id
    )
    job = response["ingestionJob"]
    job_id = job["ingestionJobId"]
    print(f"Started ingestion job {job_id}")

    deadline = time.monotonic() + timeout
    while job.get("status") not in TERMINAL_STATUSES:
        if time.monotonic() > deadline:
            print(f"❌ Timed out waiting for ingestion job {job_id} (last status {job.get('status')}).")
            return 1
        sleep(poll_interval)
        job = client.get_ingestion_job(
            knowledgeBaseId=knowledge_base_id,
            dataSourceId=data_source_id,
            ingestionJobId=job_id,
        )["ingestionJob"]

    status = job["status"]
    counts = _statistics(job)
    print(f"Ingestion job {job_id} finished with status {status}")
    print(
        f"Documents scanned: {counts['scanned']}, "
        f"indexed: {counts['indexed']}, failed: {counts['failed']}"
    )

    reasons = job.get("failureReasons") or []
    if status != "COMPLETE" or counts["failed"] > 0:
        for reason in reasons:
            print(f"❌ Failure reason: {reason}")
        if not reasons:
            print("❌ No failure reasons were reported.")
        return 1
    print("✅ Ingestion completed with no failed documents.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--docs-dir", type=Path, default=DEFAULT_DOCS_DIR,
                        help="Corpus directory (default: knowledge_base_docs/)")
    parser.add_argument("--knowledge-base-id", default=os.environ.get("KNOWLEDGE_BASE_ID"),
                        help="Knowledge base ID (env: KNOWLEDGE_BASE_ID)")
    parser.add_argument("--data-source-id", default=os.environ.get("KNOWLEDGE_BASE_DATA_SOURCE_ID"),
                        help="Data source ID (env: KNOWLEDGE_BASE_DATA_SOURCE_ID)")
    parser.add_argument("--validate-only", action="store_true",
                        help="Run the PII scan only; make no AWS calls")
    parser.add_argument("--poll-interval", type=float, default=5.0, help="Seconds between status polls")
    parser.add_argument("--timeout", type=float, default=1800.0, help="Max seconds to wait for the job")
    return parser


def main(argv: list[str] | None = None, client=None) -> int:
    args = build_parser().parse_args(argv)

    if not run_pii_scan(args.docs_dir):
        return 1
    if args.validate_only:
        return 0

    if not args.knowledge_base_id or not args.data_source_id:
        print("❌ KNOWLEDGE_BASE_ID and KNOWLEDGE_BASE_DATA_SOURCE_ID (or the matching "
              "--knowledge-base-id/--data-source-id flags) are required.")
        return 2

    if client is None:
        sys.path.insert(0, str(REPO_ROOT))
        from config import create_boto3_client

        client = create_boto3_client("bedrock-agent")

    return run_ingestion(
        client, args.knowledge_base_id, args.data_source_id, args.poll_interval, args.timeout
    )


if __name__ == "__main__":
    sys.exit(main())
