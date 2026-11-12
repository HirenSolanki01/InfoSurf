"""Lightweight secret scanner and redaction helper for ingested source text."""

from __future__ import annotations

import re

_REDACTION_MARKER = "[REDACTED_SECRET]"

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]*?"
        r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    ),
    re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"),
    re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
)


def redact_secrets(text: str) -> tuple[str, int]:
    """Redact common API keys, private keys, and JWTs before storage or indexing."""
    if not text:
        return text, 0

    redacted = text
    total_count = 0
    for pattern in _SECRET_PATTERNS:
        redacted, count = pattern.subn(_REDACTION_MARKER, redacted)
        total_count += count

    return redacted, total_count
