"""Mask secrets in text a model will read. Plain code; snapshots stay raw.

Emails are kept on purpose: the recipient address is evidence when a customer did
not get an email (owner, 29 Nov 2026). Ids (correlation, trace, document) are kept.
"""

from __future__ import annotations

import re

MASK = "<redacted>"

# A presigned S3 URL is a working download link until it expires; these three
# parameters are what make it work.
_PRESIGNED = re.compile(r"(X-Amz-(?:Credential|Security-Token|Signature)=)[^&\s\"'<>]+")
# Long-term (AKIA) and temporary (ASIA) access key ids.
_ACCESS_KEY_ID = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_JWT = re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+")
_BEARER = re.compile(r"(\bBearer\s+)[\w.~+/=-]+", re.IGNORECASE)

# Field names whose value is a secret. Whole names only: "tokenCount" is not a token.
_KEYS = (
    r"authorization|cookie|set-cookie|password|passwd|secret|client[_-]?secret"
    r"|x-api-key|api[_-]?key|access[_-]?token|refresh[_-]?token|token"
)
# "key":"value" (JSON) and key: 'value' (util.inspect).
_QUOTED_FIELD = re.compile(
    rf"(?<![\w-])([\"']?)(?:{_KEYS})\1(\s*[:=]\s*)([\"'])(?:\\.|(?!\3).)*\3",
    re.IGNORECASE,
)
# Cookie: a=b; c=d (a header line: the value runs to the end of the line).
_HEADER_LINE = re.compile(rf"(?im)^(\s*(?:{_KEYS})\s*:\s*)(?![\"']).+$")
# ?api_key=value&…
_QUERY_PARAM = re.compile(rf"([?&](?:{_KEYS})=)[^&\s\"'<>]+", re.IGNORECASE)


def _mask_quoted(m: re.Match[str]) -> str:
    quote = m.group(3)
    return m.group(0)[: m.start(3) - m.start(0)] + f"{quote}{MASK}{quote}"


def redact(text: str) -> str:
    """Return the text with secrets replaced by a mask.

    @param text - Log lines, a digest or a Timeline, as a model would read them
    @returns The same text, secrets masked
    """
    text = _PRESIGNED.sub(rf"\g<1>{MASK}", text)
    text = _ACCESS_KEY_ID.sub(MASK, text)
    text = _JWT.sub(MASK, text)
    text = _BEARER.sub(rf"\g<1>{MASK}", text)
    text = _QUOTED_FIELD.sub(_mask_quoted, text)
    text = _HEADER_LINE.sub(rf"\g<1>{MASK}", text)
    return _QUERY_PARAM.sub(rf"\g<1>{MASK}", text)
