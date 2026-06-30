"""
normalizers.py
~~~~~~~~~~~~~~
Pure normalization functions. No side effects, no I/O.
Each function takes a raw value and returns a normalized value or None.
"""

import re
import unicodedata
from datetime import datetime
from typing import Optional

try:
    import phonenumbers
    HAS_PHONENUMBERS = True
except ImportError:
    HAS_PHONENUMBERS = False

# ---------------------------------------------------------------------------
# Name normalization
# ---------------------------------------------------------------------------

def normalize_name(raw: Optional[str]) -> Optional[str]:
    """Collapse whitespace, title-case, strip punctuation artifacts."""
    if not raw or not isinstance(raw, str):
        return None
    name = unicodedata.normalize("NFC", raw.strip())
    name = re.sub(r"\s+", " ", name)          # collapse internal whitespace
    name = re.sub(r"[^\w\s\-\'\.]", "", name) # remove junk chars
    name = name.strip()
    if len(name) < 2:
        return None
    # Title-case each word but preserve existing caps for acronyms > 2 chars
    return " ".join(
        w.capitalize() if w.islower() or w.isupper() else w
        for w in name.split()
    )


# ---------------------------------------------------------------------------
# Email normalization
# ---------------------------------------------------------------------------

def normalize_email(raw: Optional[str]) -> Optional[str]:
    """Lowercase, strip whitespace, basic RFC5322 validation."""
    if not raw or not isinstance(raw, str):
        return None
    email = raw.strip().lower()
    # Basic structure check
    pattern = r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$"
    if not re.match(pattern, email):
        return None
    return email


# ---------------------------------------------------------------------------
# Phone normalization
# ---------------------------------------------------------------------------

def normalize_phone(raw: Optional[str], default_region: str = "US") -> Optional[str]:
    """
    Return E.164 format (+14155550192) or None if unparseable.
    Falls back to digit-only string if phonenumbers library unavailable.
    """
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not HAS_PHONENUMBERS:
        digits = re.sub(r"\D", "", raw)
        return f"+{digits}" if len(digits) >= 7 else None
    try:
        parsed = phonenumbers.parse(raw, default_region)
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(
                parsed, phonenumbers.PhoneNumberFormat.E164
            )
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Date normalization
# ---------------------------------------------------------------------------

_DATE_FORMATS = [
    "%Y-%m-%d", "%Y-%m", "%Y/%m/%d", "%m/%d/%Y",
    "%B %Y", "%b %Y", "%Y",
]

def normalize_date(raw) -> Optional[str]:
    """Return YYYY-MM or YYYY-MM-DD string, or None."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return str(int(raw))  # year only
    raw = str(raw).strip()
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(raw, fmt)
            if fmt == "%Y-%m":
                return raw
            return dt.strftime("%Y-%m-%d") if "%d" in fmt else dt.strftime("%Y-%m")
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Location normalization
# ---------------------------------------------------------------------------

# Coarse country name → ISO-3166-1-alpha-2 mapping (top tech hubs)
_COUNTRY_MAP = {
    "united states": "US", "usa": "US", "us": "US", "united states of america": "US",
    "united kingdom": "GB", "uk": "GB", "great britain": "GB",
    "canada": "CA", "india": "IN", "germany": "DE", "france": "FR",
    "singapore": "SG", "australia": "AU", "netherlands": "NL",
    "sweden": "SE", "norway": "NO", "japan": "JP", "china": "CN",
    "israel": "IL", "brazil": "BR", "poland": "PL", "ukraine": "UA",
}

_US_STATE_MAP = {
    "california": "CA", "ca": "CA", "new york": "NY", "ny": "NY",
    "texas": "TX", "tx": "TX", "washington": "WA", "wa": "WA",
    "massachusetts": "MA", "ma": "MA", "illinois": "IL",
}

def normalize_location(raw: Optional[str]) -> Optional[dict]:
    """
    Parse free-text location into {city, region, country}.
    Country is ISO-3166-1-alpha-2 when recognizable.
    """
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    parts = [p.strip() for p in raw.split(",")]
    city = region = country = None

    if len(parts) >= 3:
        city, region_raw, country_raw = parts[0], parts[1], parts[2]
        region = _US_STATE_MAP.get(region_raw.lower(), region_raw)
        country = _COUNTRY_MAP.get(country_raw.strip().lower(), country_raw.strip().upper()[:2])
    elif len(parts) == 2:
        city = parts[0]
        candidate = parts[1].strip()
        # Try to detect if second part is a country or a US state
        iso = _COUNTRY_MAP.get(candidate.lower())
        state = _US_STATE_MAP.get(candidate.lower())
        if iso:
            country = iso
        elif state:
            region = state
            country = "US"
        else:
            region = candidate
    else:
        city = parts[0]

    # Infer country from common US state abbreviations in region
    if region and not country:
        country = _US_STATE_MAP.get(region.lower()) and "US"

    return {k: v for k, v in {"city": city, "region": region, "country": country}.items() if v}


# ---------------------------------------------------------------------------
# Skill canonicalization
# ---------------------------------------------------------------------------

_SKILL_ALIASES: dict[str, str] = {
    # Languages
    "python": "Python", "py": "Python",
    "golang": "Go", "go": "Go",
    "javascript": "JavaScript", "js": "JavaScript",
    "typescript": "TypeScript", "ts": "TypeScript",
    "java": "Java",
    "c++": "C++", "cpp": "C++",
    "c#": "C#", "csharp": "C#",
    "rust": "Rust",
    "ruby": "Ruby",
    "scala": "Scala",
    "kotlin": "Kotlin",
    "swift": "Swift",
    "r": "R",
    # ML / Data
    "pytorch": "PyTorch", "torch": "PyTorch",
    "tensorflow": "TensorFlow", "tf": "TensorFlow",
    "jax": "JAX",
    "sklearn": "scikit-learn", "scikit-learn": "scikit-learn",
    "cuda": "CUDA",
    "transformers": "Transformers (HuggingFace)",
    "reinforcement learning": "Reinforcement Learning", "rl": "Reinforcement Learning",
    # Infrastructure
    "kubernetes": "Kubernetes", "k8s": "Kubernetes",
    "docker": "Docker",
    "grpc": "gRPC",
    "kafka": "Apache Kafka",
    "postgresql": "PostgreSQL", "postgres": "PostgreSQL",
    "mysql": "MySQL",
    "mongodb": "MongoDB",
    "redis": "Redis",
    "elasticsearch": "Elasticsearch",
    "spanner": "Google Spanner",
    "bigtable": "Google Bigtable",
    "dynamodb": "Amazon DynamoDB",
    # Cloud
    "aws": "AWS",
    "gcp": "Google Cloud",
    "azure": "Microsoft Azure",
    # Frameworks / Tools
    "react": "React",
    "node.js": "Node.js", "nodejs": "Node.js",
    "shell": "Shell/Bash", "bash": "Shell/Bash",
    "distributed systems": "Distributed Systems",
    "multi-agent systems": "Multi-Agent Systems",
}

def canonicalize_skill(raw: Optional[str]) -> Optional[str]:
    """Return canonical skill name or title-cased original if unknown."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip().strip(".,;:!?")
    key = cleaned.lower()
    if not key:
        return None
    return _SKILL_ALIASES.get(key, cleaned.title())
