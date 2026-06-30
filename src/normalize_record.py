"""
normalize_record.py
~~~~~~~~~~~~~~~~~~~~
Bridges extractors.py (raw, source-shaped records) and merger.py
(expects normalized records with canonical field names/types).

This is the "normalize" stage of the pipeline:
  detect -> extract -> normalize -> merge -> confidence -> project -> validate
"""

from normalizers import (
    normalize_name, normalize_email, normalize_phone,
    normalize_date, normalize_location, canonicalize_skill,
)


def normalize_record(raw: dict, default_region: str = "US") -> dict:
    """
    Takes one RawCandidate (from extractors.py) and returns a normalized
    record ready for merging. Garbage/unparseable values become None
    rather than being silently dropped from the record shape.
    """
    name = normalize_name(raw.get("full_name"))

    emails = []
    for e in raw.get("emails") or []:
        ne = normalize_email(e)
        if ne and ne not in emails:
            emails.append(ne)

    phones = []
    for p in raw.get("phones") or []:
        npn = normalize_phone(p, default_region)
        if npn and npn not in phones:
            phones.append(npn)

    location = normalize_location(raw.get("location_raw"))

    headline = raw.get("headline")
    if headline:
        headline = headline.strip()

    years_experience = raw.get("years_experience")
    try:
        years_experience = float(years_experience) if years_experience is not None else None
    except (ValueError, TypeError):
        years_experience = None

    # Skills: canonicalize + dedupe, attach base confidence by source type
    base_conf = 0.6 if raw.get("_source_type") == "structured" else 0.4
    seen = set()
    skills = []
    for s in raw.get("skills_raw") or []:
        canon = canonicalize_skill(s)
        if canon and canon.lower() not in seen:
            seen.add(canon.lower())
            skills.append({
                "name": canon,
                "confidence": base_conf,
                "sources": [raw.get("_source")],
            })

    # Experience: normalize dates
    experience = []
    for exp in raw.get("experience") or []:
        experience.append({
            "company": exp.get("company"),
            "title": exp.get("title"),
            "start": normalize_date(exp.get("start")),
            "end": normalize_date(exp.get("end")),
            "summary": exp.get("summary"),
        })

    # Education
    education = []
    for ed in raw.get("education") or []:
        education.append({
            "institution": ed.get("institution"),
            "degree": ed.get("degree"),
            "field": ed.get("field"),
            "end_year": ed.get("end_year"),
        })

    return {
        "full_name": name,
        "emails": emails,
        "phones": phones,
        "location": location,
        "headline": headline,
        "years_experience": years_experience,
        "skills": skills,
        "experience": experience,
        "education": education,
        "links": raw.get("links") or {"github": None, "linkedin": None, "other": []},
        "_source": raw.get("_source"),
        "_source_type": raw.get("_source_type"),
    }
