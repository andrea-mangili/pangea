"""Observable-secret patterns shared by memory-write-guard and brain_lint.

Pattern-based detection is incomplete by nature: it catches common key formats
and obvious assignments, not every secret. It never prints matched values.
"""
from __future__ import annotations

import re
from typing import Optional

SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    # Not inside a word or a hyphenated slug (`...23-sk-v1-...`, raw ids); a diff's removed line
    # (`-sk-...` at line start) still matches, so redaction keeps it.
    ("sk-style-key", re.compile(r"(?<!\w-)(?<!\w)sk-(?:proj-)?[A-Za-z0-9_\-]{32,}")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{50,}")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("secret-assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|secret|passw(?:or)?d|access[_-]?token|auth[_-]?token|client[_-]?secret)"
        r"\b['\"]?\s*[:=]\s*['\"]?(?=[A-Za-z0-9/+_\-]*\d)[A-Za-z0-9/+_\-]{16,}")),
    # Credentials inside a URL (scheme, `://`, user, `:`, password, `@`, host): userinfo holding a `:`.
    # Security review 0.3.64, finding 2 (2026-12-07).
    ("url-credentials", re.compile(r"\b[A-Za-z][A-Za-z0-9+.\-]*://[^\s/:@'\"]*:[^\s/@'\"]+@")),
]

SECRET_FILE_RE = re.compile(
    r"(^|/)(\.env(\..*)?|credentials\.json|token\.json|[^/]*\.pem|[^/]*\.key|id_rsa[^/]*)$")


def scan_secrets(text: object) -> Optional[str]:
    """Return the name of the first matching pattern, or None."""
    if not isinstance(text, str) or not text:
        return None
    for name, pat in SECRET_PATTERNS:
        if pat.search(text):
            return name
    return None
