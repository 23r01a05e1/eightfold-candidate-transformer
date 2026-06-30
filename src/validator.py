"""
validator.py
~~~~~~~~~~~~
Validates projected output against the requested schema before
it's returned. Degrades gracefully — never crashes the pipeline,
always returns a (is_valid, errors) tuple so the caller can decide
whether to emit a partial/flagged record instead of failing hard.
"""

from typing import Any


def validate_against_schema(record: dict, config: dict) -> tuple[bool, list[str]]:
    """
    Re-checks required fields and types post-projection.
    This is a second line of defense after projector.py's inline checks —
    catches anything that slipped through (e.g. a None that should have
    errored under on_missing=error, or a type mismatch introduced by a
    custom 'from' path).
    """
    errors = list(record.get("_validation_errors", []))
    fields = config.get("fields", [])
    on_missing = config.get("on_missing", "null")

    for field_spec in fields:
        path = field_spec.get("path")
        required = field_spec.get("required", False)
        expected_type = field_spec.get("type", "string")

        if path not in record:
            if required and on_missing != "omit":
                errors.append(f"Required field '{path}' absent from output.")
            continue

        value = record[path]
        if value is None:
            if required:
                errors.append(f"Required field '{path}' is null.")
            continue

        if not _type_ok(value, expected_type):
            errors.append(
                f"Field '{path}': value does not match declared type '{expected_type}'."
            )

    is_valid = not any("Required" in e for e in errors)  # type mismatches are warnings, not fatal
    return is_valid, errors


def _type_ok(value: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type in ("string[]", "object[]"):
        return isinstance(value, list)
    if expected_type == "number":
        return isinstance(value, (int, float))
    if expected_type == "object":
        return isinstance(value, dict)
    return True


def validate_batch(records: list[dict], config: dict) -> dict:
    """
    Validate a full batch. Returns summary stats + per-record results.
    Degradation policy: invalid records are flagged but still included
    in output (with _validation_errors attached) rather than dropped —
    a hiring tool should never silently lose a candidate.
    """
    results = []
    valid_count = 0
    for record in records:
        is_valid, errors = validate_against_schema(record, config)
        if errors:
            record["_validation_errors"] = errors
        elif "_validation_errors" in record:
            del record["_validation_errors"]
        if is_valid:
            valid_count += 1
        results.append(record)

    return {
        "records": results,
        "total": len(records),
        "valid": valid_count,
        "flagged": len(records) - valid_count,
    }
