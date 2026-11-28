"""Seam: the rendered lines -> a digest of problems, one per kind of line.

Line shapes copied from live pre-prod, 2026-11-27 (ids and addresses replaced):
the emailer (mt-logger JSON) writes each failure twice, with and without the
payload; the resolver (pino) uses numeric levels and `msg`; the notification
service prints util.inspect objects that the renderer has already rejoined.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from triage.logs import LogQuery, ServiceMap
from triage.logs.digest import format_digest, format_problem, problems, read_line
from triage.logs.render import LogView, render

NOW = datetime(2026, 11, 27, 17, 20, 0, tzinfo=UTC)

EMAILER = "cc-121-emailer"
RESOLVER = "cc-031-mt-audit-log-resolver-service-preprod"
MTCONNECT = "cc-125-mtconnect-api"
TEMPLATE_MISSING = (
    "Template missing for templateKey: en_notifExportFailed with no fallback template"
)
STACK = (
    "TemplateMissingException: Template missing\n"
    "    at getTemplateName (payloadHelper.js:45:11)"
)


def _corr(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-000000000000"


def _emailer_with_payload(corr: str) -> str:
    return json.dumps(
        {
            "context": {
                "class": "TemplateMissingException",
                "correlationId": corr,
                "missingTemplateKey": "en_notifExportFailed",
                "msg": {"correlationId": corr, "payload": {"to": ["someone@example.com"]}},
                "serviceName": "mtf-emailer",
                "stack": STACK,
            },
            "level": "error",
            "message": TEMPLATE_MISSING,
        },
    )


def _emailer_without_payload() -> str:
    return json.dumps(
        {
            "context": {
                "class": "TemplateMissingException",
                "ctx": "Error while creating email payload",
                "missingTemplateKey": "en_notifExportFailed",
                "serviceName": "mtf-emailer",
                "stack": STACK,
            },
            "level": "error",
            "message": TEMPLATE_MISSING,
        },
    )


def _resolver_binding() -> str:
    return json.dumps(
        {
            "level": 50,
            "time": 1795799349294,
            "serviceName": "mt-events-resolver-service",
            "detail": "Expected ConnectionOpenOk; got <ConnectionClose channel:0>",
            "error": {},
            "msg": "Failed to ensure resolver queue binding",
        },
    )


def _mtconnect_auth(corr: str) -> str:
    return json.dumps(
        {
            "context": {
                "correlationId": corr,
                "error": "User data not found in Redis or Authorizer",
                "serviceName": "mtconnect-api",
            },
            "level": "error",
            "message": "Authorization orchestrator failed",
        },
    )


NOTIFICATION_EVENT = "\n".join(
    [
        "{",
        "  context: {",
        "    serviceName: 'mt-notification-service',",
        f"    correlationId: '{_corr(7)}',",
        "    status: 202",
        "  },",
        "  'x-correlation-id': undefined,",
        "  level: 'info',",
        "  message: 'Beacon signal request succeeded',",
        "  trace_id: 'bea2272d84507f447f53288b708f4f17'",
        "}",
    ],
)


POD = "6c7798bdc6-scmkc"


def _hit(ts: str, deployment: str, message: str, pod: str = POD) -> dict[str, Any]:
    kubernetes = {"deployment": {"name": deployment}, "pod": {"name": f"{deployment}-{pod}"}}
    return {"_source": {"@timestamp": ts, "message": message, "kubernetes": kubernetes}}


def _view(hits: list[dict[str, Any]], total: int | None = None) -> LogView:
    response = {"hits": {"total": {"value": total or len(hits)}, "hits": hits}}
    q = LogQuery(level="error", last_minutes=15)
    return render(q, response, ServiceMap.load(), now=NOW)


def _mixed() -> LogView:
    hits = []
    for i, ts in enumerate(["17:13:45.320", "17:14:11.726", "17:15:11.737"]):
        hits.append(_hit(f"2026-11-27T{ts}Z", EMAILER, _emailer_with_payload(_corr(i))))
        hits.append(_hit(f"2026-11-27T{ts}Z", EMAILER, _emailer_without_payload()))
    for ts in ["17:09:09.294", "17:09:39.289", "17:10:09.290", "17:10:39.291"]:
        hits.append(_hit(f"2026-11-27T{ts}Z", RESOLVER, _resolver_binding(), pod="86c9fc5dc-g8zzj"))
    hits.append(_hit("2026-11-27T17:11:39.283Z", MTCONNECT, _mtconnect_auth(_corr(9))))
    return _view(hits)


# --- Reading one line ---


def test_mt_logger_line_gives_headline_detail_level_and_correlation_id() -> None:
    fields = read_line(_emailer_with_payload(_corr(1)))

    assert fields.headline == TEMPLATE_MISSING
    assert fields.detail == "TemplateMissingException"
    assert fields.level == "error"
    assert fields.correlation_id == _corr(1)


def test_pino_line_has_a_numeric_level_and_msg() -> None:
    fields = read_line(_resolver_binding())

    assert fields.headline == "Failed to ensure resolver queue binding"
    assert fields.detail == "Expected ConnectionOpenOk; got <ConnectionClose channel:0>"
    assert fields.level == "error"
    assert fields.correlation_id == ""


def test_util_inspect_event_is_read_like_json() -> None:
    fields = read_line(NOTIFICATION_EVENT)

    assert fields.headline == "Beacon signal request succeeded"
    assert fields.level == "info"
    assert fields.correlation_id == _corr(7)


def test_a_plain_text_line_is_its_own_headline() -> None:
    fields = read_line('::ffff:10.62.150.63 - - "GET /api/v1/preferences/me HTTP/1.1" 200')

    assert fields.headline == '::ffff:10.62.150.63 - - "GET /api/v1/preferences/me HTTP/1.1" 200'
    assert fields.detail == ""


# --- Grouping ---


def test_lines_of_one_kind_are_one_problem_largest_first() -> None:
    found = problems(_mixed())

    assert [(p.service, p.headline, len(p.lines)) for p in found] == [
        ("emailer", TEMPLATE_MISSING, 6),
        ("resolver", "Failed to ensure resolver queue binding", 4),
        ("mtconnect-api", "Authorization orchestrator failed", 1),
    ]
    assert found[0].correlation_ids == [_corr(0), _corr(1), _corr(2)]


def test_ids_and_numbers_do_not_split_a_problem() -> None:
    hits = [
        _hit("2026-11-27T17:00:00Z", EMAILER, f"Retry 3 for {_corr(1)} failed"),
        _hit("2026-11-27T17:00:01Z", EMAILER, f"Retry 4 for {_corr(2)} failed"),
    ]

    assert len(problems(_view(hits))) == 1


def test_a_steady_repeat_shows_its_period_and_an_irregular_one_does_not() -> None:
    found = {p.service: p for p in problems(_mixed())}

    assert found["resolver"].period() == 30
    assert found["emailer"].period() is None


# --- Text ---


def test_digest_numbers_the_problems_and_says_how_many_lines() -> None:
    text = format_digest(_mixed(), hint="show 1 · /raw")

    assert text.splitlines()[0] == (
        "11 error lines · preprod · 2026-11-27 17:05:00 → 17:20:00 UTC · 3 kinds"
    )
    assert " 1. emailer        " + TEMPLATE_MISSING in text
    assert "TemplateMissingException · 6 lines · 17:13:45 → 17:15:11 · 3 correlation ids" in text
    assert "4 lines · 17:09:09 → 17:10:39, every 30 s · 1 pod" in text
    assert "show 1 · /raw" in text
    assert "Dashboards: https://" in text


def test_digest_says_when_the_limit_cut_the_results() -> None:
    hits = [_hit("2026-11-27T17:00:00Z", EMAILER, "boom")]

    first = format_digest(_view(hits, total=1234), hint="").splitlines()[0]

    assert first.endswith("· 1 kind · newest 1 of 1234 matching lines")


def test_show_prints_the_shortest_line_pretty_with_its_stack() -> None:
    emailer = problems(_mixed())[0]

    text = format_problem(emailer, 1)

    assert "someone@example.com" not in text
    assert '"ctx": "Error while creating email payload"' in text
    assert "    at getTemplateName (payloadHelper.js:45:11)" in text
    assert f"Correlation ids (3): {_corr(0)}, {_corr(1)}, {_corr(2)}" in text
