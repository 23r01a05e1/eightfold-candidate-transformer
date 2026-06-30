"""
merger.py
~~~~~~~~~
Merges normalized candidate records from multiple sources into
one canonical profile per candidate.

Strategy:
1. Identity resolution — group records by (name, email) fuzzy match.
2. Field-level conflict resolution — prefer structured over unstructured;
   prefer more complete values; prefer more recent sources.
3. Confidence scoring — 0.0–1.0 based on source count, field coverage,
   and data quality signals.
"""

import hashlib
import re
from typing import Optional


# ---------------------------------------------------------------------------
# Identity resolution — match key
# ---------------------------------------------------------------------------

def _name_key(name: Optional[str]) -> str:
    """Normalized key for name matching."""
    if not name:
        return ""
    return re.sub(r"\s+", " ", name.lower().strip())


def _email_key(emails: list[str]) -> set[str]:
    return {e.lower().strip() for e in emails if e}


def _candidate_id(name: Optional[str], emails: list[str]) -> str:
    """Stable hash-based ID."""
    primary = (emails[0] if emails else "") or (name or "unknown")
    return "cand_" + hashlib.md5(primary.lower().encode()).hexdigest()[:12]


def _records_match(a: dict, b: dict) -> bool:
    """
    Two records match if they share at least one email,
    or if their normalized names are identical and at least one phone matches.
    """
    emails_a = _email_key(a.get("emails", []))
    emails_b = _email_key(b.get("emails", []))
    if emails_a & emails_b:
        return True
    if _name_key(a.get("full_name")) == _name_key(b.get("full_name")):
        # Same name — require at least one phone match OR same GitHub link
        phones_a = set(a.get("phones", []))
        phones_b = set(b.get("phones", []))
        if phones_a & phones_b:
            return True
        gh_a = (a.get("links") or {}).get("github")
        gh_b = (b.get("links") or {}).get("github")
        if gh_a and gh_b and gh_a == gh_b:
            return True
    return False


def group_by_identity(records: list[dict], normalized_map: dict) -> list[list[dict]]:
    """
    Union-find grouping: returns clusters of RAW records that belong to
    the same candidate. Matching itself is performed on the NORMALIZED
    versions (normalized_map: id(raw_record) -> normalized_record) so that
    e.g. "+1-415-555-0192" and "4155550192" are recognized as the same
    phone number, and "Alice.J@Gmail.com" matches "alice.j@gmail.com".
    Matching on raw strings would under-merge in exactly these cases.
    """
    groups: list[list[dict]] = []
    for record in records:
        norm_record = normalized_map.get(id(record), record)
        matched = False
        for group in groups:
            if any(
                _records_match(norm_record, normalized_map.get(id(existing), existing))
                for existing in group
            ):
                group.append(record)
                matched = True
                break
        if not matched:
            groups.append([record])
    return groups


# ---------------------------------------------------------------------------
# Field-level conflict resolution
# ---------------------------------------------------------------------------

_SOURCE_PRIORITY = {
    "ats_json": 3,
    "recruiter_csv": 2,
    "recruiter_notes": 1,
    "github": 1,
}

def _source_rank(record: dict) -> int:
    return _SOURCE_PRIORITY.get(record.get("_source", ""), 0)


def _best_value(field: str, records: list[dict]) -> tuple:
    """
    Pick the best value for a scalar field across records.
    Returns (value, source, method).
    Prefers: structured sources > unstructured; non-None > None; longer > shorter.
    """
    candidates = [
        (r.get(field), r.get("_source", "unknown"), _source_rank(r))
        for r in records
        if r.get(field) is not None
    ]
    if not candidates:
        return (None, None, "missing")
    # Sort: higher source rank first, then longer string second
    def sort_key(item):
        val, _, rank = item
        length = len(str(val)) if val else 0
        return (rank, length)
    candidates.sort(key=sort_key, reverse=True)
    val, source, _ = candidates[0]
    method = "best_source" if len(candidates) == 1 else "conflict_resolved"
    return (val, source, method)


def _merge_list_field(field: str, records: list[dict]) -> tuple:
    """
    Merge list fields (emails, phones, skills_raw) by union across sources.
    Returns (merged_list, provenance_dict).
    """
    seen = set()
    merged = []
    prov = {}
    for r in sorted(records, key=_source_rank, reverse=True):
        source = r.get("_source", "unknown")
        for item in r.get(field) or []:
            if item and item.lower() not in seen:
                seen.add(item.lower())
                merged.append(item)
                prov[item] = source
    return merged, prov


def _merge_experience(records: list[dict]) -> list[dict]:
    """Deduplicate experience entries by (company, title)."""
    seen = set()
    merged = []
    for r in sorted(records, key=_source_rank, reverse=True):
        for exp in r.get("experience") or []:
            key = (
                (exp.get("company") or "").lower(),
                (exp.get("title") or "").lower(),
            )
            if key not in seen and any(k for k in key):
                seen.add(key)
                merged.append(exp)
    return merged


def _merge_education(records: list[dict]) -> list[dict]:
    """Deduplicate education entries by institution."""
    seen = set()
    merged = []
    for r in sorted(records, key=_source_rank, reverse=True):
        for ed in r.get("education") or []:
            key = (ed.get("institution") or "").lower()
            if key and key not in seen:
                seen.add(key)
                merged.append(ed)
    return merged


def _merge_links(records: list[dict]) -> dict:
    merged = {"github": None, "linkedin": None, "other": []}
    for r in records:
        links = r.get("links") or {}
        if links.get("github") and not merged["github"]:
            merged["github"] = links["github"]
        if links.get("linkedin") and not merged["linkedin"]:
            merged["linkedin"] = links["linkedin"]
        for o in links.get("other") or []:
            if o not in merged["other"]:
                merged["other"].append(o)
    return merged


# ---------------------------------------------------------------------------
# Confidence scoring
# ---------------------------------------------------------------------------

def compute_confidence(profile: dict, num_sources: int) -> float:
    """
    0.0–1.0 confidence score based on:
    - Number of corroborating sources (up to 0.4)
    - Field coverage (up to 0.4)
    - Data quality signals (up to 0.2)
    """
    # Source signal
    source_score = min(num_sources / 3.0, 1.0) * 0.4

    # Coverage: count non-null key fields
    key_fields = ["full_name", "emails", "phones", "location", "headline",
                  "years_experience", "skills", "experience", "education"]
    filled = sum(1 for f in key_fields if profile.get(f))
    coverage_score = (filled / len(key_fields)) * 0.4

    # Quality signals
    quality = 0.0
    if profile.get("emails"):
        quality += 0.05
    if profile.get("phones"):
        quality += 0.05
    if profile.get("experience"):
        quality += 0.05
    if profile.get("education"):
        quality += 0.05

    return round(min(source_score + coverage_score + quality, 1.0), 3)


# ---------------------------------------------------------------------------
# Main merge function
# ---------------------------------------------------------------------------

def merge_group(records: list[dict], normalized_map: dict) -> dict:
    """
    Takes a cluster of raw records and their corresponding normalized dicts.
    Returns one merged canonical profile.
    """
    # Attach normalized versions for field merging
    norm_records = [normalized_map.get(id(r), r) for r in records]

    provenance = {}

    # --- full_name ---
    name_val, name_src, name_method = _best_value("full_name", norm_records)
    provenance["full_name"] = {"source": name_src, "method": name_method}

    # --- emails ---
    emails, email_prov = _merge_list_field("emails", norm_records)
    provenance["emails"] = {"source": list(set(email_prov.values())), "method": "union"}

    # --- phones ---
    phones, phone_prov = _merge_list_field("phones", norm_records)
    provenance["phones"] = {"source": list(set(phone_prov.values())), "method": "union"}

    # --- location ---
    loc_val, loc_src, loc_method = _best_value("location", norm_records)
    provenance["location"] = {"source": loc_src, "method": loc_method}

    # --- headline ---
    hl_val, hl_src, hl_method = _best_value("headline", norm_records)
    provenance["headline"] = {"source": hl_src, "method": hl_method}

    # --- years_experience ---
    ye_val, ye_src, ye_method = _best_value("years_experience", norm_records)
    provenance["years_experience"] = {"source": ye_src, "method": ye_method}

    # --- skills ---
    raw_skills_list = []
    for r in norm_records:
        for sk in r.get("skills") or []:
            raw_skills_list.append((sk, r.get("_source")))

    seen_skills: dict[str, dict] = {}
    for (skill_obj, src) in raw_skills_list:
        sname = skill_obj.get("name", "")
        if sname not in seen_skills:
            seen_skills[sname] = {
                "name": sname,
                "confidence": skill_obj.get("confidence", 0.5),
                "sources": [src],
            }
        else:
            if src not in seen_skills[sname]["sources"]:
                seen_skills[sname]["sources"].append(src)
                # Corroboration boosts confidence
                seen_skills[sname]["confidence"] = min(
                    seen_skills[sname]["confidence"] + 0.2, 1.0
                )
    skills = list(seen_skills.values())
    provenance["skills"] = {"source": "union", "method": "corroboration_boosted"}

    # --- experience ---
    experience = _merge_experience(norm_records)
    provenance["experience"] = {"source": "merged", "method": "deduped_by_company_title"}

    # --- education ---
    education = _merge_education(norm_records)
    provenance["education"] = {"source": "merged", "method": "deduped_by_institution"}

    # --- links ---
    links = _merge_links(norm_records)

    candidate_id = _candidate_id(name_val, emails)

    profile = {
        "candidate_id": candidate_id,
        "full_name": name_val,
        "emails": emails,
        "phones": phones,
        "location": loc_val,
        "links": links,
        "headline": hl_val,
        "years_experience": ye_val,
        "skills": skills,
        "experience": experience,
        "education": education,
        "provenance": provenance,
        "overall_confidence": None,  # filled after
    }
    profile["overall_confidence"] = compute_confidence(profile, len(records))
    return profile
