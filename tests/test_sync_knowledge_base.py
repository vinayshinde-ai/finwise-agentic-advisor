"""Tests for scripts/sync_knowledge_base.py (tasks 6.1-6.4) and the seed corpus (9.1).

All AWS clients are mocked; no AWS calls are made.
Property tests use the project's Hypothesis ``ci`` profile (100 examples) from conftest.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import sync_knowledge_base as sync  # noqa: E402

DOCS_DIR = REPO_ROOT / "knowledge_base_docs"

CLEAN_TEXT = st.text(
    alphabet=st.sampled_from(list("abcdefghijklmnopqrstuvwxyz ABCDEF\n.,-")), max_size=200
)
PII_SNIPPETS = st.sampled_from(
    [
        "jane.doe@example.com",
        "user_1+tag@mail.example.org",
        "555-123-4567",
        "(555) 123-4567",
        "+1 555 123 4567",
        "123-45-6789",
        "4111 1111 1111 1111",
        "4111111111111111",
    ]
)


# ---------------------------------------------------------------------------
# Property 5 (task 6.2)
# ---------------------------------------------------------------------------
class TestPiiScannerProperty:
    @given(prefix=CLEAN_TEXT, suffix=CLEAN_TEXT, snippet=PII_SNIPPETS)
    def test_pii_flagged(self, prefix: str, suffix: str, snippet: str) -> None:
        """Feature: knowledge-base, Property 5: scanner flags documents containing PII.

        **Validates: Requirements 2.9**
        """
        assert sync.scan_text(f"{prefix} {snippet} {suffix}")

    @given(text=CLEAN_TEXT)
    def test_clean_not_flagged(self, text: str) -> None:
        """Feature: knowledge-base, Property 5: clean documents are not flagged.

        **Validates: Requirements 2.9**
        """
        assert sync.scan_text(text) == []


# ---------------------------------------------------------------------------
# PII scan unit tests (task 6.1)
# ---------------------------------------------------------------------------
class TestPiiScanDirectory:
    def test_flags_only_matching_file(self, tmp_path: Path) -> None:
        (tmp_path / "clean.md").write_text("A deductible is $1,000,000 maybe.")
        (tmp_path / "dirty.md").write_text("Contact jane@example.com today")
        assert list(sync.scan_directory(tmp_path)) == [tmp_path / "dirty.md"]

    def test_evaluation_set_excluded(self, tmp_path: Path) -> None:
        (tmp_path / "evaluation_set.json").write_text("jane@example.com")
        assert sync.corpus_files(tmp_path) == []
        assert sync.scan_directory(tmp_path) == {}

    def test_main_exits_nonzero_before_aws_on_pii(self, tmp_path: Path, capsys) -> None:
        (tmp_path / "dirty.md").write_text("call 555-123-4567")
        client = MagicMock()
        code = sync.main(
            ["--docs-dir", str(tmp_path), "--knowledge-base-id", "KB", "--data-source-id", "DS"],
            client=client,
        )
        assert code == 1
        assert "dirty.md" in capsys.readouterr().out
        client.start_ingestion_job.assert_not_called()

    def test_validate_only_makes_no_aws_calls(self, tmp_path: Path) -> None:
        (tmp_path / "ok.md").write_text("plain text")
        client = MagicMock()
        assert sync.main(["--docs-dir", str(tmp_path), "--validate-only"], client=client) == 0
        client.start_ingestion_job.assert_not_called()

    def test_missing_ids_returns_usage_error(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.delenv("KNOWLEDGE_BASE_ID", raising=False)
        monkeypatch.delenv("KNOWLEDGE_BASE_DATA_SOURCE_ID", raising=False)
        (tmp_path / "ok.md").write_text("plain text")
        assert sync.main(["--docs-dir", str(tmp_path)], client=MagicMock()) == 2


# ---------------------------------------------------------------------------
# Seed corpus (task 9.1)
# ---------------------------------------------------------------------------
class TestSeedCorpus:
    def test_corpus_size_and_clean(self) -> None:
        files = sync.corpus_files(DOCS_DIR)
        assert 20 <= len(files) <= 50
        assert sync.scan_directory(DOCS_DIR) == {}

    def test_corpus_excludes_evaluation_set(self) -> None:
        assert "evaluation_set.json" not in {p.name for p in sync.corpus_files(DOCS_DIR)}
        assert (DOCS_DIR / "evaluation_set.json").exists()

    @pytest.mark.parametrize("prefix", ["glossary", "faq", "disclaimer", "product_guide"])
    def test_covers_required_categories(self, prefix: str) -> None:
        assert any(p.name.startswith(prefix) for p in sync.corpus_files(DOCS_DIR))

    def test_no_crypto_investment_advice_terms(self) -> None:
        for p in sync.corpus_files(DOCS_DIR):
            text = p.read_text().lower()
            assert "bitcoin" not in text and "buy crypto" not in text, p.name


# ---------------------------------------------------------------------------
# Ingestion (tasks 6.3 / 6.4)
# ---------------------------------------------------------------------------
def _job(status: str, scanned=0, new=0, modified=0, failed=0, reasons=None) -> dict:
    job = {
        "ingestionJobId": "JOB1",
        "status": status,
        "statistics": {
            "numberOfDocumentsScanned": scanned,
            "numberOfNewDocumentsIndexed": new,
            "numberOfModifiedDocumentsIndexed": modified,
            "numberOfDocumentsFailed": failed,
        },
    }
    if reasons:
        job["failureReasons"] = reasons
    return {"ingestionJob": job}


def _client(start: dict, *polls: dict) -> MagicMock:
    client = MagicMock()
    client.start_ingestion_job.return_value = start
    client.get_ingestion_job.side_effect = list(polls)
    return client


class TestIngestion:
    def test_zero_failures(self, capsys) -> None:
        client = _client(
            _job("STARTING"),
            _job("IN_PROGRESS"),
            _job("COMPLETE", scanned=24, new=20, modified=4, failed=0),
        )
        code = sync.run_ingestion(client, "KB", "DS", sleep=lambda s: None)
        out = capsys.readouterr().out
        assert code == 0
        assert "scanned: 24" in out and "indexed: 24" in out and "failed: 0" in out
        client.start_ingestion_job.assert_called_once_with(knowledgeBaseId="KB", dataSourceId="DS")
        assert client.get_ingestion_job.call_count == 2

    def test_some_failures(self, capsys) -> None:
        client = _client(
            _job("STARTING"),
            _job("COMPLETE", scanned=24, new=22, failed=2, reasons=["Unsupported file type: x.bin"]),
        )
        code = sync.run_ingestion(client, "KB", "DS", sleep=lambda s: None)
        out = capsys.readouterr().out
        assert code == 1
        assert "scanned: 24" in out and "indexed: 22" in out and "failed: 2" in out
        assert "Unsupported file type: x.bin" in out

    def test_failed_status_exits_nonzero(self, capsys) -> None:
        client = _client(_job("STARTING"), _job("FAILED", reasons=["Access denied"]))
        assert sync.run_ingestion(client, "KB", "DS", sleep=lambda s: None) == 1
        assert "Access denied" in capsys.readouterr().out

    def test_already_terminal_start_response_skips_polling(self) -> None:
        client = _client(_job("COMPLETE", scanned=1, new=1))
        assert sync.run_ingestion(client, "KB", "DS", sleep=lambda s: None) == 0
        client.get_ingestion_job.assert_not_called()

    def test_timeout(self, capsys) -> None:
        client = MagicMock()
        client.start_ingestion_job.return_value = _job("STARTING")
        client.get_ingestion_job.return_value = _job("IN_PROGRESS")
        assert sync.run_ingestion(client, "KB", "DS", timeout=-1, sleep=lambda s: None) == 1
        assert "Timed out" in capsys.readouterr().out

    def test_main_reads_ids_from_env(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("KNOWLEDGE_BASE_ID", "KBENV")
        monkeypatch.setenv("KNOWLEDGE_BASE_DATA_SOURCE_ID", "DSENV")
        (tmp_path / "ok.md").write_text("plain text")
        client = _client(_job("COMPLETE", scanned=1, new=1))
        assert sync.main(["--docs-dir", str(tmp_path)], client=client) == 0
        client.start_ingestion_job.assert_called_once_with(
            knowledgeBaseId="KBENV", dataSourceId="DSENV"
        )
