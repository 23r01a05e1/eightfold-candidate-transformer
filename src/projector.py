"""
projector.py
~~~~~~~~~~~~
Applies a runtime output config to a canonical profile.

The config can:
  - Select a subset of fields
  - Rename fields via "from" key
  - Toggle provenance and confidence
  - Set on_missing behaviour: "null" | "omit" | "error"
  - Apply per-field normalization hints (E164, canonical) — already done
    upstream; this layer validates and flags remaining issues.

Clean separation: canonical profile is NEVER mutated; projection
returns a new dict.
"""

import json
import re
from copy import deepcopy
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Path resolver — resolves "emails[0]", "skills[].name", etc.
# ---------------------------------------------------------------------------

def _resolve_path(profile: dict, path: str) -> Any:
    """
    Resolve a dotted / indexed path against a profile dict.
    Supports:
      "emails"         → profile["emails"]
      "emails[0]"      → profile["emails"][0]
      "skills[].name"  → [s["name"] for s in profile["skills"]]
    Returns None if path is missing or index out of range.
    """
    try:
        # Handle array wildcard: "skills[].name"
        if "[]." in path:
            parts = path.split("[].", 1)
            arr = _resolve_path(profile, parts[0])
            if not isinstance(arr, list):
                return None
            subkey = parts[1]
            return [item.get(subkey) for item in arr if isinstance(item, dict)]

        # Handle indexed access: "emails[0]"
        idx_match = re.match(r"^([\w_]+)\[(\d+)\]$", path)
        if idx_match:
            key, idx = idx_match.group(1), int(idx_match.group(2))
            arr = profile.get(key)
            if isinstance(arr, list) and idx < len(arr):
                return arr[idx]
            return None

        # Simple key
        return profile.get(path)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Value validator
# ---------------------------------------------------------------------------

def _validate_type(value: Any, expected_type: str) -> bool:
    if value is None:
        return True  # missing handled separately
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type in ("string[]", "object[]"):
        return isinstance(value, list)
    if expected_type == "number":
        return isinstance(value, (int, float))
    if expected_type == "object":
        return isinstance(value, dict)
    return True  # unknown type → pass through


# ---------------------------------------------------------------------------
# Main projection function
# ---------------------------------------------------------------------------

def project(profile: dict, config: dict) -> dict:
    """
    Apply config to a canonical profile. Returns projected dict.

    Config shape (see sample_inputs/config_*.json):
    {
      "fields": [
        {"path": "full_name", "type": "string", "required": bool,
         "from": "...", "normalize": "..."},
        ...
      ],
      "include_confidence": bool,
      "on_missing": "null" | "omit" | "error"
    }
    """
    on_missing = config.get("on_missing", "null")
    include_confidence = config.get("include_confidence", True)
    fields = config.get("fields", [])
    errors = []
    result = {}

    for field_spec in fields:
        out_path = field_spec.get("path")
        in_path = field_spec.get("from", out_path)  # "from" → rename
        required = field_spec.get("required", False)
        expected_type = field_spec.get("type", "string")

        value = _resolve_path(profile, in_path)

        # Missing value handling
        if value is None or value == [] or value == {}:
            if required:
                errors.append(f"Required field '{out_path}' is missing.")
                result[out_path] = None
            elif on_missing == "null":
                result[out_path] = None
            elif on_missing == "omit":
                pass  # don't include the key
            elif on_missing == "error":
                errors.append(f"Field '{out_path}' missing — on_missing=error.")
            continue

        # Type validation (log warning, don't crash)
        if not _validate_type(value, expected_type):
            errors.append(
                f"Field '{out_path}': expected {expected_type}, "
                f"got {type(value).__name__}."
            )

        result[out_path] = value

    # Inject confidence if requested
    if include_confidence:
        result["overall_confidence"] = profile.get("overall_confidence")
        result["provenance"] = profile.get("provenance")

    if errors:
        result["_validation_errors"] = errors

    return result


# ---------------------------------------------------------------------------
# Load config from file or use default
# ---------------------------------------------------------------------------

def load_config(path: Optional[str]) -> dict:
    if not path:
        return _default_config()
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[WARN] Could not load config {path}: {e}. Using default.")
        return _default_config()


def _default_config() -> dict:
    return {
        "fields": [
            {"path": "candidate_id",      "type": "string",   "required": True},
            {"path": "full_name",          "type": "string",   "required": True},
            {"path": "emails",             "type": "string[]", "required": True},
            {"path": "phones",             "type": "string[]"},
            {"path": "location",           "type": "object"},
            {"path": "links",              "type": "object"},
            {"path": "headline",           "type": "string"},
            {"path": "years_experience",   "type": "number"},
            {"path": "skills",             "type": "object[]"},
            {"path": "experience",         "type": "object[]"},
            {"path": "education",          "type": "object[]"},
        ],
        "include_confidence": True,
        "on_missing": "null",
    }
