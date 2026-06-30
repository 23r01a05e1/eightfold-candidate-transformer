"""
extractors.py
~~~~~~~~~~~~~
Source-specific extractors. Each returns a list of RawCandidate dicts
with a consistent internal shape before normalization.

RawCandidate shape:
  {
    "full_name": str | None,
    "emails": [str],
    "phones": [str],
    "location_raw": str | None,
    "headline": str | None,
    "years_experience": int | float | None,
    "skills_raw": [str],
    "experience": [{"company", "title", "start", "end", "summary"}],
    "education": [{"institution", "degree", "field", "end_year"}],
    "links": {"github": str | None, "linkedin": str | None, "other": [str]},
    "_source": str,        # source label
    "_source_type": str,   # "structured" | "unstructured"
  }
"""

import csv
import json
import re
import io
from pathlib import Path
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _clean(v) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    return s if s else None


def _split_skills(raw: str) -> list[str]:
    return [s.strip() for s in re.split(r"[;,|]", raw) if s.strip()]


def _empty_candidate(source: str, source_type: str) -> dict:
    return {
        "full_name": None,
        "emails": [],
        "phones": [],
        "location_raw": None,
        "headline": None,
        "years_experience": None,
        "skills_raw": [],
        "experience": [],
        "education": [],
        "links": {"github": None, "linkedin": None, "other": []},
        "_source": source,
        "_source_type": source_type,
    }


# ---------------------------------------------------------------------------
# Structured: Recruiter CSV
# ---------------------------------------------------------------------------

def extract_recruiter_csv(path: str) -> list[dict]:
    """
    Columns (flexible): name/full_name, email, phone, current_company,
    title/job_title, location, skills.
    """
    results = []
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                # Normalize column names
                row = {k.strip().lower(): _clean(v) for k, v in row.items()}
                c = _empty_candidate("recruiter_csv", "structured")
                c["full_name"] = row.get("name") or row.get("full_name")
                email = row.get("email") or row.get("email_address")
                if email:
                    c["emails"].append(email)
                phone = row.get("phone") or row.get("phone_number") or row.get("mobile")
                if phone:
                    c["phones"].append(phone)
                c["location_raw"] = row.get("location") or row.get("city")
                company = row.get("current_company") or row.get("company")
                title = row.get("title") or row.get("job_title")
                if company or title:
                    c["experience"].append({
                        "company": company, "title": title,
                        "start": None, "end": None, "summary": None
                    })
                    c["headline"] = f"{title} at {company}" if title and company else (title or company)
                skills_raw = row.get("skills") or ""
                c["skills_raw"] = _split_skills(skills_raw)
                results.append(c)
    except Exception as e:
        print(f"[WARN] recruiter_csv extraction error: {e}")
    return results


# ---------------------------------------------------------------------------
# Structured: ATS JSON blob
# ---------------------------------------------------------------------------

_ATS_FIELD_MAP = {
    "name": "full_name", "applicant_name": "full_name", "candidate_name": "full_name",
    "email": "email", "contact_email": "email", "applicant_email": "email",
    "phone": "phone", "mobile": "phone", "contact_phone": "phone",
    "location": "location_raw", "geo": "location_raw", "city": "location_raw",
    "years_exp": "years_experience", "years_experience": "years_experience",
    "bio": "headline",
}

def extract_ats_json(path: str) -> list[dict]:
    """
    ATS JSON — field names differ from canonical schema.
    Handles both array of candidates and single-object blobs.
    """
    results = []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = [data]
        for record in data:
            if not isinstance(record, dict):
                continue
            c = _empty_candidate("ats_json", "structured")
            # Map fields flexibly
            for raw_key, value in record.items():
                canon = _ATS_FIELD_MAP.get(raw_key.lower())
                if canon == "full_name":
                    c["full_name"] = _clean(value)
                elif canon == "email":
                    if e := _clean(value):
                        c["emails"].append(e)
                elif canon == "phone":
                    if p := _clean(value):
                        c["phones"].append(p)
                elif canon == "location_raw":
                    c["location_raw"] = _clean(value)
                elif canon == "years_experience":
                    try:
                        c["years_experience"] = float(value) if value is not None else None
                    except (ValueError, TypeError):
                        pass
                elif canon == "headline":
                    c["headline"] = _clean(value)
            # Skills from tags or skills key
            tags = record.get("tags") or record.get("skills") or []
            c["skills_raw"] = [_clean(t) for t in tags if _clean(t)]
            # Experience / work history
            for wh in record.get("work_history") or []:
                c["experience"].append({
                    "company": _clean(wh.get("company")),
                    "title": _clean(wh.get("role") or wh.get("title")),
                    "start": _clean(wh.get("from") or wh.get("start")),
                    "end": _clean(wh.get("to") or wh.get("end")),
                    "summary": _clean(wh.get("desc") or wh.get("summary")),
                })
            # Education
            for ed in record.get("education_records") or record.get("education") or []:
                c["education"].append({
                    "institution": _clean(ed.get("school") or ed.get("institution")),
                    "degree": _clean(ed.get("degree")),
                    "field": _clean(ed.get("field")),
                    "end_year": _clean(ed.get("grad_year") or ed.get("end_year")),
                })
            results.append(c)
    except Exception as e:
        print(f"[WARN] ats_json extraction error: {e}")
    return results


# ---------------------------------------------------------------------------
# Unstructured: GitHub profiles JSON (simulates API response)
# ---------------------------------------------------------------------------

def extract_github_profiles(path: str) -> list[dict]:
    """
    GitHub API profile data. Extracts name, email, bio, location,
    languages from repos as skills.
    """
    results = []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = [data]
        for profile in data:
            if not isinstance(profile, dict):
                continue
            c = _empty_candidate("github", "unstructured")
            c["full_name"] = _clean(profile.get("name"))
            email = _clean(profile.get("email"))
            if email:
                c["emails"].append(email)
            c["location_raw"] = _clean(profile.get("location"))
            c["headline"] = _clean(profile.get("bio"))
            gh_url = _clean(profile.get("html_url"))
            if gh_url:
                c["links"]["github"] = gh_url
            blog = _clean(profile.get("blog"))
            if blog and blog.startswith("http"):
                c["links"]["other"].append(blog)
            # Skills from languages field + repo languages
            langs = list(profile.get("languages") or [])
            for repo in profile.get("repos") or []:
                lang = _clean(repo.get("language"))
                if lang and lang not in langs:
                    langs.append(lang)
            c["skills_raw"] = langs
            results.append(c)
    except Exception as e:
        print(f"[WARN] github extraction error: {e}")
    return results


# ---------------------------------------------------------------------------
# Unstructured: Recruiter notes (.txt) — NLP-lite regex extraction
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"[\w.+\-]+@[\w.\-]+\.[a-zA-Z]{2,}")
_PHONE_RE = re.compile(r"(\+?[\d\s\-\.\(\)]{7,})")
_GITHUB_RE = re.compile(r"github\.com/([\w\-]+)", re.I)
_LINKEDIN_RE = re.compile(r"linkedin\.com/in/([\w\-]+)", re.I)
_YEARS_RE = re.compile(r"(\d+)\s*year[s]?\s*(of\s*)?(post[- ]PhD\s*)?exp", re.I)
_NAME_RE = re.compile(r"Candidate\s*:\s*(.+)")

def extract_recruiter_notes(path: str) -> list[dict]:
    """
    Free-text recruiter notes. Split on '---' separators.
    Use regex to pull structured data from prose.
    """
    results = []
    try:
        text = Path(path).read_text(encoding="utf-8")
        blocks = re.split(r"\n---+\n", text)
        for block in blocks:
            block = block.strip()
            if not block:
                continue

            # Skip obvious garbage / spam blocks
            if not re.search(r"Candidate\s*:", block, re.I):
                continue
            name_match = _NAME_RE.search(block)
            if not name_match:
                continue
            raw_name = name_match.group(1).strip()
            if raw_name.lower() in ("unknown", "spam entry", "unknown / spam entry"):
                continue

            c = _empty_candidate("recruiter_notes", "unstructured")
            c["full_name"] = raw_name

            c["emails"] = list(set(_EMAIL_RE.findall(block)))

            # Phone - grab candidates, filter out junk
            for m in _PHONE_RE.finditer(block):
                digits = re.sub(r"\D", "", m.group(1))
                if len(digits) >= 7:
                    c["phones"].append(m.group(1).strip())

            # Years of experience
            yr_m = _YEARS_RE.search(block)
            if yr_m:
                c["years_experience"] = int(yr_m.group(1))

            # Links
            gh = _GITHUB_RE.search(block)
            if gh:
                c["links"]["github"] = f"https://github.com/{gh.group(1)}"
            li = _LINKEDIN_RE.search(block)
            if li:
                c["links"]["linkedin"] = f"https://linkedin.com/in/{li.group(1)}"

            # Skills: look for "Skills: X, Y, Z" line
            skill_match = re.search(r"[Ss]kills?\s*:\s*(.+)", block)
            if skill_match:
                c["skills_raw"] = _split_skills(skill_match.group(1))

            # Headline: first meaningful sentence after name line
            for line in block.split("\n"):
                line = line.strip()
                if line.startswith("Candidate:") or not line:
                    continue
                c["headline"] = line[:200]
                break

            results.append(c)
    except Exception as e:
        print(f"[WARN] recruiter_notes extraction error: {e}")
    return results
