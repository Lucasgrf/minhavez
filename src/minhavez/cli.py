"""CLI entrypoints for M0 DOU/INLABS source validation and local segmentation."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from minhavez.adapters.inlabs import InlabsDouCollector, InlabsXmlParser
from minhavez.adapters.local_storage import LocalObjectStorage
from minhavez.application.ingestion import M0IngestionService
from minhavez.domain.models import GazetteSection, RawEditionArtifact
from minhavez.domain.segmentation import compute_sha256


def _build_collector_from_env() -> InlabsDouCollector:
    email = os.environ.get("DOU_INLABS_EMAIL") or os.environ.get("DOU_INLABS_USERNAME", "")
    password = os.environ.get("DOU_INLABS_PASSWORD", "")
    return InlabsDouCollector(email=email, password=password)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MinhaVez M0 DOU/INLABS source validation CLI.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_fetch = subparsers.add_parser("fetch-edition", help="Fetch and segment a single DOU edition.")
    p_fetch.add_argument("--date", required=True, help="Edition date (YYYY-MM-DD).")
    p_fetch.add_argument("--section", default="DO2", choices=[s.value for s in GazetteSection])
    p_fetch.add_argument("--storage-dir", type=Path, default=Path("data/raw"))

    p_week = subparsers.add_parser(
        "fetch-week", help="Fetch and segment N consecutive days ending at --end-date."
    )
    p_week.add_argument("--days", type=int, default=7, help="Number of days to inspect.")
    p_week.add_argument("--end-date", default=date.today().isoformat(), help="End date YYYY-MM-DD.")
    p_week.add_argument("--section", default="DO2", choices=[s.value for s in GazetteSection])
    p_week.add_argument("--storage-dir", type=Path, default=Path("data/raw"))

    p_local = subparsers.add_parser(
        "parse-local", help="Archive and segment an already-downloaded local INLABS ZIP."
    )
    p_local.add_argument("--zip", required=True, type=Path, help="Path to local INLABS ZIP file.")
    p_local.add_argument("--date", required=True, help="Edition date (YYYY-MM-DD).")
    p_local.add_argument("--section", default="DO2", choices=[s.value for s in GazetteSection])
    p_local.add_argument("--storage-dir", type=Path, default=Path("data/raw"))

    args = parser.parse_args(argv)
    section = GazetteSection(args.section)
    storage = LocalObjectStorage(args.storage_dir)

    if args.command == "parse-local":
        zip_bytes = args.zip.read_bytes()
        pub_date = date.fromisoformat(args.date)
        artifact = RawEditionArtifact(
            source_key="dou_inlabs_local",
            section=section,
            publication_date=pub_date,
            official_url=f"local://{args.zip.name}",
            filename=args.zip.name,
            content_type="application/zip",
            content_hash=compute_sha256(zip_bytes),
            raw_bytes=zip_bytes,
        )
        service = M0IngestionService(source=None, storage=storage, parser=InlabsXmlParser())
        summary, _ = service.process_artifact(artifact)
        print(summary.model_dump_json(indent=2))
        return 0

    collector = _build_collector_from_env()
    service = M0IngestionService(source=collector, storage=storage, parser=InlabsXmlParser())

    if args.command == "fetch-edition":
        summary = service.ingest_date(date.fromisoformat(args.date), section)
        print(summary.model_dump_json(indent=2))
        return 0

    if args.days < 1:
        parser.error("--days must be >= 1.")

    end_d = date.fromisoformat(args.end_date)
    start_d = end_d - timedelta(days=args.days - 1)
    summaries = service.ingest_range(start_d, end_d, section)
    print(json.dumps([s.model_dump(mode="json") for s in summaries], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
