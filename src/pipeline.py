#!/usr/bin/env python3
"""
pipeline.py
~~~~~~~~~~~
Multi-Source Candidate Data Transformer — main entry point / CLI.

Pipeline stages:
  detect -> extract -> normalize -> merge -> confidence -> project -> validate

Usage:
  python pipeline.py --csv sample_inputs/recruiter.csv \\
                      --ats sample_inputs/ats.json \\
                      --github sample_inputs/github_profiles.json \\
                      --notes sample_inputs/recruiter_notes.txt \\
                      --config sample_inputs/config_default.json \\
                      --out output/profiles.json
"""

import argparse
import json
import sys
from pathlib import Path

from extractors import (
    extract_recruiter_csv, extract_ats_json,
    extract_github_profiles, extract_recruiter_notes,
)
from normalize_record import normalize_record
from merger import group_by_identity, merge_group
from projector import project, load_config
from validator import validate_batch


# ---------------------------------------------------------------------------
# Stage 1: Detect + Extract
# ---------------------------------------------------------------------------

_EXTRACTOR_MAP = {
    "csv": extract_recruiter_csv,
    "ats": extract_ats_json,
    "github": extract_github_profiles,
    "notes": extract_recruiter_notes,
}


def detect_and_extract(args) -> list[dict]:
    """
    Runs the appropriate extractor for each provided source file.
    Missing files are skipped with a warning (graceful degradation —
    the assignment explicitly allows any source to be absent).
    """
    all_raw = []
    sources_used = []

    for arg_name, extractor in _EXTRACTOR_MAP.items():
        path = getattr(args, arg_name, None)
        if not path:
            continue
        if not Path(path).exists():
            print(f"[WARN] Source file not found, skipping: {path}", file=sys.stderr)
            continue
        try:
            records = extractor(path)
            print(f"[INFO] {arg_name}: extracted {len(records)} record(s) from {path}")
            all_raw.extend(records)
            sources_used.append(arg_name)
        except Exception as e:
            print(f"[WARN] Failed to extract {arg_name} ({path}): {e}", file=sys.stderr)

    if not sources_used:
        print("[ERROR] No valid source files provided or all failed to parse.", file=sys.stderr)

    return all_raw


# ---------------------------------------------------------------------------
# Stage 2-4: Normalize -> Merge -> Confidence
# ---------------------------------------------------------------------------

def build_canonical_profiles(raw_records: list[dict], default_region: str = "US") -> list[dict]:
    """
    Normalizes each raw record, clusters by identity, and merges each
    cluster into one canonical profile with provenance + confidence.
    """
    if not raw_records:
        return []

    normalized_map = {}
    for r in raw_records:
        normalized_map[id(r)] = normalize_record(r, default_region)

    clusters = group_by_identity(raw_records, normalized_map)
    print(f"[INFO] Resolved {len(raw_records)} raw record(s) into {len(clusters)} candidate(s)")

    profiles = []
    for cluster in clusters:
        profile = merge_group(cluster, normalized_map)
        # Skip fully-empty merged profiles (e.g. garbage source rows)
        if not profile.get("full_name") and not profile.get("emails"):
            print(f"[WARN] Dropping unidentifiable record (no name/email): {profile.get('candidate_id')}")
            continue
        profiles.append(profile)

    return profiles


# ---------------------------------------------------------------------------
# Stage 5-6: Project -> Validate
# ---------------------------------------------------------------------------

def project_and_validate(profiles: list[dict], config: dict) -> dict:
    projected = [project(p, config) for p in profiles]
    return validate_batch(projected, config)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description="Eightfold Multi-Source Candidate Data Transformer"
    )
    p.add_argument("--csv", help="Path to recruiter CSV export")
    p.add_argument("--ats", help="Path to ATS JSON blob")
    p.add_argument("--github", help="Path to GitHub profiles JSON")
    p.add_argument("--notes", help="Path to recruiter notes .txt file")
    p.add_argument("--config", help="Path to output config JSON (default schema if omitted)")
    p.add_argument("--region", default="US", help="Default region for phone parsing (ISO-2, default: US)")
    p.add_argument("--out", default="output/profiles.json", help="Output JSON file path")
    p.add_argument("--pretty", action="store_true", default=True, help="Pretty-print output JSON")
    return p.parse_args()


def main():
    args = parse_args()

    if not any([args.csv, args.ats, args.github, args.notes]):
        print("[ERROR] No input sources provided. Use --csv/--ats/--github/--notes.", file=sys.stderr)
        sys.exit(1)

    # Stage 1
    raw_records = detect_and_extract(args)

    # Stage 2-4
    profiles = build_canonical_profiles(raw_records, default_region=args.region)

    # Stage 5-6
    config = load_config(args.config)
    result = project_and_validate(profiles, config)

    # Output
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result["records"], f, indent=2 if args.pretty else None, ensure_ascii=False)

    print(f"\n[SUMMARY] Total candidates: {result['total']} | "
          f"Schema-valid: {result['valid']} | Flagged: {result['flagged']}")
    print(f"[OUTPUT] Written to {out_path}")


if __name__ == "__main__":
    main()
