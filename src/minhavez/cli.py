"""CLI entrypoints for M0 DOU/INLABS validation and M1 Golden Set candidate sampling."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from minhavez.adapters.inlabs import InlabsDouCollector, InlabsXmlParser
from minhavez.adapters.local_storage import LocalObjectStorage
from minhavez.application.ingestion import M0IngestionService
from minhavez.application.sampling import sample_stratified_candidates
from minhavez.domain.models import GazetteSection, RawEditionArtifact, SegmentedAct
from minhavez.domain.segmentation import compute_sha256, segment_articles

_ZIP_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})-([A-Z0-9]+)\.zip$", re.IGNORECASE)


def _build_collector_from_env() -> InlabsDouCollector:
    email = os.environ.get("DOU_INLABS_EMAIL") or os.environ.get("DOU_INLABS_USERNAME", "")
    password = os.environ.get("DOU_INLABS_PASSWORD", "")
    return InlabsDouCollector(email=email, password=password)


def _sample_archived_editions(
    *,
    raw_dir: Path,
    out_path: Path,
    target_count: int,
) -> dict[str, object]:
    parser = InlabsXmlParser()
    all_acts: list[SegmentedAct] = []
    zips_scanned = 0

    for zip_file in sorted(raw_dir.rglob("*.zip")):
        match = _ZIP_DATE_RE.search(zip_file.name)
        if not match:
            continue
        try:
            pub_date = date.fromisoformat(match.group(1))
            section = GazetteSection(match.group(2).upper())
        except ValueError:
            continue
        articles = parser.parse_zip_bytes(zip_file.read_bytes(), section, pub_date)
        all_acts.extend(segment_articles(articles))
        zips_scanned += 1

    sampled = sample_stratified_candidates(all_acts, target_count=target_count)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(
            {
                "case_id": f"{act.publication_date.isoformat()}-{act.article_id}",
                "stable_key": act.stable_key,
                "publication_date": act.publication_date.isoformat(),
                "section": act.section.value,
                "identifica": act.identifica,
                "official_url": act.official_url,
                "disposition": act.disposition.value,
                "act_hint": act.act_hint.value,
                "layout_flags": act.layout_flags,
                "raw_excerpt": act.normalized_text,
            },
            ensure_ascii=False,
        )
        for act in sampled
    ]
    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    hint_counts = Counter(act.act_hint.value for act in sampled)
    flag_counts = Counter(flag for act in sampled for flag in act.layout_flags)
    return {
        "zips_scanned": zips_scanned,
        "total_segmented": len(all_acts),
        "sampled_count": len(sampled),
        "output_path": str(out_path),
        "hint_counts": dict(sorted(hint_counts.items())),
        "layout_flag_counts": dict(sorted(flag_counts.items())),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MinhaVez DOU/INLABS & M1 sampling CLI.")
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

    p_sample = subparsers.add_parser(
        "sample-m1", help="Create a stratified Golden Set candidate JSONL from archived ZIPs."
    )
    p_sample.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    p_sample.add_argument("--out", type=Path, default=Path("data/processed/m1_candidates.jsonl"))
    p_sample.add_argument("--count", type=int, default=100)

    args = parser.parse_args(argv)

    if args.command == "sample-m1":
        if args.count < 1:
            parser.error("--count must be >= 1.")
        summary_dict = _sample_archived_editions(
            raw_dir=args.raw_dir,
            out_path=args.out,
            target_count=args.count,
        )
        print(json.dumps(summary_dict, indent=2))
        return 0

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
