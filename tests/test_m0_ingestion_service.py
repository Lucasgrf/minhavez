"""Integration-style unit tests for M0 ingestion service and CLI commands."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest

from minhavez.adapters.inlabs import InlabsXmlParser
from minhavez.adapters.local_storage import LocalObjectStorage
from minhavez.application.ingestion import M0IngestionService
from minhavez.cli import _build_collector_from_env
from minhavez.domain.models import GazetteSection, RawEditionArtifact
from minhavez.domain.segmentation import compute_sha256


def _make_zip(article_body_html: str) -> bytes:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<xml>
  <article id="777" pubName="DO2" artType="Portaria" pubDate="11/12/2026"
           artCategory="Órgão Fictício" editionNumber="238" numberPage="5"
           pdfPage="https://www.in.gov.br/web/dou/-/portaria-777">
    <body>
      <Identifica>PORTARIA SINTÉTICA Nº 777</Identifica>
      <Texto><![CDATA[{article_body_html}]]></Texto>
    </body>
  </article>
</xml>""".encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("777.xml", xml)
    return buf.getvalue()


class _FakeWeeklySource:
    adapter_key = "dou_inlabs"

    def __init__(self, payloads_by_date: dict[date, bytes | None]) -> None:
        self._payloads = payloads_by_date

    def fetch_edition(
        self,
        publication_date: date,
        section: GazetteSection = GazetteSection.DO2,
    ) -> RawEditionArtifact | None:
        raw = self._payloads.get(publication_date)
        if raw is None:
            return None
        return RawEditionArtifact(
            source_key=self.adapter_key,
            section=section,
            publication_date=publication_date,
            official_url=f"https://inlabs.in.gov.br/index.php?p={publication_date.isoformat()}",
            filename=f"{publication_date.isoformat()}-{section.value}.zip",
            content_type="application/zip",
            content_hash=compute_sha256(raw),
            raw_bytes=raw,
        )


def test_ingestion_service_processes_week_idempotently_with_zero_pii_summary(
    tmp_path: Path,
) -> None:
    relevant_zip = _make_zip(
        "<p>Resolve nomear para concurso público Edital 01/2026: "
        "CANDIDATO SINTETICO CONFIDENCIAL, 1º lugar.</p>"
    )
    unrelated_zip = _make_zip("<p>Resolve conceder aposentadoria voluntária.</p>")

    source = _FakeWeeklySource(
        {
            date(2026, 12, 7): relevant_zip,
            date(2026, 12, 8): None,  # simulated non-publication day
            date(2026, 12, 9): unrelated_zip,
        }
    )
    storage = LocalObjectStorage(tmp_path / "raw")
    service = M0IngestionService(source=source, storage=storage, parser=InlabsXmlParser())

    first_run = service.ingest_range(date(2026, 12, 7), date(2026, 12, 9), GazetteSection.DO2)
    assert len(first_run) == 3
    assert first_run[0].published is True
    assert first_run[0].already_archived is False
    assert first_run[0].relevant_count == 1
    assert first_run[1].published is False
    assert first_run[2].irrelevant_count == 1

    # Ensure zero candidate names appear in aggregate summary JSON
    serialized = json.dumps([s.model_dump(mode="json") for s in first_run])
    assert "CANDIDATO SINTETICO CONFIDENCIAL" not in serialized

    second_run = service.ingest_range(date(2026, 12, 7), date(2026, 12, 9), GazetteSection.DO2)
    assert second_run[0].already_archived is True
    assert second_run[2].already_archived is True


def test_cli_parse_local_zip_outputs_zero_pii_summary(tmp_path: Path) -> None:
    zip_path = tmp_path / "2026-12-11-DO2.zip"
    storage_dir = tmp_path / "raw"
    zip_path.write_bytes(
        _make_zip(
            "<table><tr><td>1</td><td>CANDIDATO SINTETICO CLI</td><td>Ampla</td></tr></table>"
            "<p>Concurso público Edital 09/2026 — nomeação.</p>"
        )
    )

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "minhavez.cli",
            "parse-local",
            "--zip",
            str(zip_path),
            "--date",
            "2026-12-11",
            "--section",
            "DO2",
            "--storage-dir",
            str(storage_dir),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    summary = json.loads(proc.stdout)
    assert summary["total_articles"] == 1
    assert summary["relevant_count"] == 1
    assert summary["layout_flag_counts"]["contains_html_table"] == 1
    assert "CANDIDATO SINTETICO CLI" not in proc.stdout


def test_cli_fetch_week_rejects_non_positive_days(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "minhavez.cli",
            "fetch-week",
            "--days",
            "0",
            "--storage-dir",
            str(tmp_path),
        ],
        env={"DOU_INLABS_USERNAME": "bot@example.com", "DOU_INLABS_PASSWORD": "pw"},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 2
    assert "--days must be >= 1" in proc.stderr


def test_build_collector_from_env_supports_email_and_username_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOU_INLABS_EMAIL", "primary@example.com")
    monkeypatch.setenv("DOU_INLABS_USERNAME", "fallback@example.com")
    monkeypatch.setenv("DOU_INLABS_PASSWORD", "pw")
    collector = _build_collector_from_env()
    assert collector._email == "primary@example.com"

    monkeypatch.delenv("DOU_INLABS_EMAIL")
    collector_alias = _build_collector_from_env()
    assert collector_alias._email == "fallback@example.com"
