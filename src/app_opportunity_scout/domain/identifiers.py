"""Stable identifiers for generated Scout candidates."""

import hashlib
import re
import unicodedata


def scout_candidate_id(problem_key: str, audience_key: str, value_key: str) -> str:
    """Return the versioned ID used for exact duplicate detection."""
    canonical = "|".join(_canonicalize(value) for value in (problem_key, audience_key, value_key))
    return f"scout:v1:{hashlib.sha256(canonical.encode()).hexdigest()}"


def _canonicalize(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).lower()).strip()
