"""
test_pipeline.py
~~~~~~~~~~~~~~~~~
Covers: normalization correctness, identity resolution across
normalized (not raw) values, conflict resolution priority,
confidence scoring monotonicity, and graceful degradation on
missing/garbage sources.

Run: python3 -m pytest tests/test_pipeline.py -v
     (or: python3 tests/test_pipeline.py  to run without pytest)
"""

import sys
import os
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from normalizers import (
    normalize_phone, normalize_email, normalize_date,
    normalize_location, canonicalize_skill, normalize_name,
)
from normalize_record import normalize_record
from merger import group_by_identity, merge_group, compute_confidence
from projector import project, load_config, _default_config
from validator import validate_against_schema


# ---------------------------------------------------------------------------
# Normalizer unit tests
# ---------------------------------------------------------------------------

def test_phone_normalization_variants_converge():
    """Different formats of the same US number should normalize identically."""
    variants = ["+1-415-555-0192", "(415) 555-0192", "4155550192", "415.555.0192"]
    results = {normalize_phone(v, "US") for v in variants}
    assert len(results) == 1, f"Expected one canonical form, got {results}"
    assert results.pop() == "+14155550192"


def test_phone_invalid_returns_none():
    assert normalize_phone("INVALID_PHONE") is None
    assert normalize_phone(None) is None
    assert normalize_phone("") is None


def test_phone_international():
    result = normalize_phone("+44 20 7946 0958", "US")
    assert result == "+442079460958"


def test_email_lowercases_and_validates():
    assert normalize_email("Alice.J@GMAIL.com") == "alice.j@gmail.com"
    assert normalize_email("not-an-email") is None
    assert normalize_email(None) is None


def test_date_formats():
    assert normalize_date("2021-03") == "2021-03"
    assert normalize_date("2021-03-15") == "2021-03-15"
    assert normalize_date("March 2021") == "2021-03"
    assert normalize_date(None) is None
    assert normalize_date("garbage") is None


def test_location_three_part():
    loc = normalize_location("San Francisco, CA, USA")
    assert loc["city"] == "San Francisco"
    assert loc["region"] == "CA"
    assert loc["country"] == "US"


def test_location_handles_missing():
    assert normalize_location(None) is None
    assert normalize_location("") is None


def test_skill_canonicalization():
    assert canonicalize_skill("py") == "Python"
    assert canonicalize_skill("K8S.") == "Kubernetes"   # trailing punctuation stripped
    assert canonicalize_skill("k8s") == "Kubernetes"
    assert canonicalize_skill("SomeRandomSkill") == "Somerandomskill"  # title-cased fallback


def test_name_normalization_collapses_whitespace():
    assert normalize_name("Dan  Brown") == "Dan Brown"
    assert normalize_name("   ") is None
    assert normalize_name(None) is None


# ---------------------------------------------------------------------------
# Identity resolution tests
# ---------------------------------------------------------------------------

def test_identity_merge_via_normalized_phone():
    """
    Two raw records with phones written differently ("+1-415-555-0192" vs
    "4155550192") must merge into ONE candidate, because they normalize to
    the same E.164 number even though they share no email and the name-key
    matches. This guards against the bug where matching happens pre-normalization.
    """
    raw_a = {
        "full_name": "Alice Johnson", "emails": ["alice.j@gmail.com"],
        "phones": ["+1-415-555-0192"], "location_raw": None, "headline": None,
        "years_experience": None, "skills_raw": [], "experience": [], "education": [],
        "links": {"github": None, "linkedin": None, "other": []},
        "_source": "recruiter_csv", "_source_type": "structured",
    }
    raw_b = {
        "full_name": "Alice Johnson", "emails": ["alice.johnson@stripe.com"],
        "phones": ["4155550192"], "location_raw": None, "headline": None,
        "years_experience": None, "skills_raw": [], "experience": [], "education": [],
        "links": {"github": None, "linkedin": None, "other": []},
        "_source": "ats_json", "_source_type": "structured",
    }
    records = [raw_a, raw_b]
    normalized_map = {id(r): normalize_record(r) for r in records}
    clusters = group_by_identity(records, normalized_map)
    assert len(clusters) == 1, "Records with matching normalized phone should merge into one cluster"


def test_identity_does_not_merge_different_people_same_name():
    """Same first+last name but no shared email/phone/github => stay separate (no false merge)."""
    raw_a = {
        "full_name": "Bob Smith", "emails": ["bob1@x.com"], "phones": ["+12025550001"],
        "location_raw": None, "headline": None, "years_experience": None,
        "skills_raw": [], "experience": [], "education": [],
        "links": {"github": None, "linkedin": None, "other": []},
        "_source": "recruiter_csv", "_source_type": "structured",
    }
    raw_b = {
        "full_name": "Bob Smith", "emails": ["bob2@y.com"], "phones": ["+13035550002"],
        "location_raw": None, "headline": None, "years_experience": None,
        "skills_raw": [], "experience": [], "education": [],
        "links": {"github": None, "linkedin": None, "other": []},
        "_source": "ats_json", "_source_type": "structured",
    }
    records = [raw_a, raw_b]
    normalized_map = {id(r): normalize_record(r) for r in records}
    clusters = group_by_identity(records, normalized_map)
    assert len(clusters) == 2, "Different people sharing only a name must NOT be merged"


# ---------------------------------------------------------------------------
# Conflict resolution / confidence tests
# ---------------------------------------------------------------------------

def test_structured_source_wins_field_conflict():
    """When CSV and ATS disagree on headline, structured ATS source (rank 3) should win over CSV (rank 2)."""
    raw_csv = {
        "full_name": "X", "emails": ["x@x.com"], "phones": [],
        "location_raw": None, "headline": "Engineer", "years_experience": None,
        "skills_raw": [], "experience": [], "education": [],
        "links": {"github": None, "linkedin": None, "other": []},
        "_source": "recruiter_csv", "_source_type": "structured",
    }
    raw_ats = {
        "full_name": "X", "emails": ["x@x.com"], "phones": [],
        "location_raw": None, "headline": "Senior Software Engineer at Acme building payments",
        "years_experience": None, "skills_raw": [], "experience": [], "education": [],
        "links": {"github": None, "linkedin": None, "other": []},
        "_source": "ats_json", "_source_type": "structured",
    }
    records = [raw_csv, raw_ats]
    normalized_map = {id(r): normalize_record(r) for r in records}
    clusters = group_by_identity(records, normalized_map)
    assert len(clusters) == 1
    profile = merge_group(clusters[0], normalized_map)
    assert profile["provenance"]["headline"]["source"] == "ats_json"


def test_confidence_increases_with_more_sources():
    """A candidate seen in 3 sources should score >= one seen in only 1 source, all else equal."""
    base = {
        "full_name": "Y", "emails": ["y@y.com"], "phones": ["+15555550000"],
        "location_raw": "Boston, MA, USA", "headline": "Engineer", "years_experience": 5,
        "skills_raw": ["python"], "experience": [{"company": "A", "title": "B", "start": None, "end": None, "summary": None}],
        "education": [], "links": {"github": None, "linkedin": None, "other": []},
        "_source_type": "structured",
    }
    one_source = [{**base, "_source": "recruiter_csv"}]
    three_sources = [
        {**base, "_source": "recruiter_csv"},
        {**base, "_source": "ats_json"},
        {**base, "_source": "github", "_source_type": "unstructured"},
    ]
    nm1 = {id(r): normalize_record(r) for r in one_source}
    nm3 = {id(r): normalize_record(r) for r in three_sources}
    p1 = merge_group(one_source, nm1)
    p3 = merge_group(three_sources, nm3)
    assert p3["overall_confidence"] >= p1["overall_confidence"]


# ---------------------------------------------------------------------------
# Projection / validation tests
# ---------------------------------------------------------------------------

def test_projection_on_missing_omit():
    config = {
        "fields": [
            {"path": "full_name", "type": "string", "required": True},
            {"path": "phones", "type": "string[]"},
        ],
        "include_confidence": False,
        "on_missing": "omit",
    }
    profile = {"full_name": "Z", "phones": [], "provenance": {}, "overall_confidence": 0.5}
    result = project(profile, config)
    assert "phones" not in result, "Empty list with on_missing=omit should be excluded"
    assert result["full_name"] == "Z"


def test_projection_on_missing_null():
    config = {
        "fields": [{"path": "phones", "type": "string[]"}],
        "include_confidence": False,
        "on_missing": "null",
    }
    profile = {"phones": [], "provenance": {}, "overall_confidence": 0.5}
    result = project(profile, config)
    assert result["phones"] is None


def test_projection_rename_via_from():
    config = {
        "fields": [{"path": "primary_email", "from": "emails[0]", "type": "string"}],
        "include_confidence": False,
        "on_missing": "null",
    }
    profile = {"emails": ["a@b.com", "c@d.com"], "provenance": {}, "overall_confidence": 0.5}
    result = project(profile, config)
    assert result["primary_email"] == "a@b.com"


def test_validation_flags_missing_required_field():
    config = {"fields": [{"path": "full_name", "type": "string", "required": True}], "on_missing": "null"}
    record = {"full_name": None}
    is_valid, errors = validate_against_schema(record, config)
    assert not is_valid
    assert any("full_name" in e for e in errors)


# ---------------------------------------------------------------------------
# Test runner (works without pytest installed)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    passed, failed = 0, 0
    for t in tests:
        try:
            t()
            print(f"  PASS  {t.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"  FAIL  {t.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"  ERROR {t.__name__}: {e}")
            failed += 1
    print(f"\n{passed} passed, {failed} failed out of {len(tests)} tests")
    sys.exit(1 if failed else 0)
