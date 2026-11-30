"""Mask secrets in text a model will read. Plain code; snapshots stay raw.

Emails are kept on purpose: the recipient address is evidence when a customer did
not get an email (owner, 29 Nov 2026). Ids (correlation, trace, document) are kept.
"""

from __future__ import annotations

import re
from dataclasses import replace

from triage.logs.render import LogView
from triage.logs.timeline import Timeline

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


def _quoted_field(quote: str) -> re.Pattern[str]:
    # "key":"value" (JSON) and key: 'value' (util.inspect). The value's two
    # alternatives never match the same character, so matching stays linear; the
    # closing quote is optional because output may be cut before it.
    return re.compile(
        rf"((?<![\w-])([\"']?)(?:{_KEYS})\2\s*[:=]\s*{quote})"
        rf"(?:[^{quote}\\\n]|\\.)*({quote}?)",
        re.IGNORECASE,
    )


_QUOTED_FIELDS = [_quoted_field('"'), _quoted_field("'")]
# Cookie: a=b; c=d anywhere on a line: the value runs to the end of the line.
_HEADER = re.compile(rf"((?<![\w-])(?:{_KEYS})\s*:\s*)(?![\"'\s])[^\n]+", re.IGNORECASE)
# ?api_key=value&…
_QUERY_PARAM = re.compile(rf"([?&](?:{_KEYS})=)[^&\s\"'<>]+", re.IGNORECASE)


def redact(text: str) -> str:
    """Return the text with secrets replaced by a mask.

    @param text - Log lines, a digest or a Timeline, as a model would read them
    @returns The same text, secrets masked
    """
    text = _PRESIGNED.sub(rf"\g<1>{MASK}", text)
    text = _ACCESS_KEY_ID.sub(MASK, text)
    text = _JWT.sub(MASK, text)
    text = _BEARER.sub(rf"\g<1>{MASK}", text)
    for field in _QUOTED_FIELDS:
        text = field.sub(rf"\g<1>{MASK}\g<3>", text)
    text = _HEADER.sub(rf"\g<1>{MASK}", text)
    return _QUERY_PARAM.sub(rf"\g<1>{MASK}", text)


def redact_view(view: LogView) -> LogView:
    """The view with every line masked whole, before any formatter cuts it to a width.

    @param view - Rendered search results
    @returns A copy whose messages are redacted
    """
    by_service = {
        service: [replace(line, message=redact(line.message)) for line in lines]
        for service, lines in view.by_service.items()
    }
    return replace(view, by_service=by_service)


def redact_timelines(timelines: list[Timeline]) -> list[Timeline]:
    """The Timelines with every headline masked whole, before the formatter cuts it.

    @param timelines - From find_timelines
    @returns Copies whose entry headlines are redacted
    """
    return [
        replace(t, entries=[replace(e, headline=redact(e.headline)) for e in t.entries])
        for t in timelines
    ]
