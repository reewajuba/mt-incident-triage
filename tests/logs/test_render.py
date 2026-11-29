"""Seam: OpenSearch response -> lines grouped per service in time order, plus a Discover link.

The link format follows the Discover URLs the owner copied from Dashboards
on 2026-11-25 (data-explorer/discover, kuery language, index pattern f1f74fb0-…).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

from triage.logs import LogQuery, ServiceMap
from triage.logs.render import dashboards_link, render

NOW = datetime(2026, 11, 25, 10, 0, 0, tzinfo=UTC)


def _hit(ts: str, deployment: str | None, message: str) -> dict[str, Any]:
    source: dict[str, Any] = {"@timestamp": ts, "message": message}
    if deployment:
        source["kubernetes"] = {
            "deployment": {"name": deployment},
            "pod": {"name": f"{deployment}-7d9f-abcde"},
            "namespace": "preprod",
        }
    return {"_index": "telegraf-2026.11.25", "_id": ts, "_source": source}


def _response(hits: list[dict[str, Any]], total: int) -> dict[str, Any]:
    return {"hits": {"total": {"value": total, "relation": "eq"}, "hits": hits}}


def test_each_line_keeps_the_index_and_id_of_its_document() -> None:
    response = _response([_hit("2026-11-25T09:59:00Z", "cc-121-emailer", "sent")], total=1)

    view = render(LogQuery(services=["emailer"]), response, ServiceMap.load(), now=NOW)

    assert view.by_service["emailer"][0].ref == "telegraf-2026.11.25/2026-11-25T09:59:00Z"


def test_lines_are_grouped_per_service_in_time_order() -> None:
    # Newest-first, as the cluster returns them for newest_first=True.
    response = _response(
        [
            _hit("2026-11-25T09:59:00Z", "cc-121-emailer", "sent"),
            _hit("2026-11-25T09:58:00Z", "cc-031-mt-notification-service-preprod", "created"),
            _hit("2026-11-25T09:57:00Z", "cc-121-emailer", "rendered"),
            _hit("2026-11-25T09:56:00Z", "cc-031-mt-notification-service-preprod", "matched"),
        ],
        total=1234,
    )
    q = LogQuery(services=["notification", "emailer"])

    view = render(q, response, ServiceMap.load(), now=NOW)

    assert view.total == 1234
    assert view.shown == 4
    assert list(view.by_service) == ["notification", "emailer"]
    assert [ln.message for ln in view.by_service["notification"]] == ["matched", "created"]
    assert [ln.message for ln in view.by_service["emailer"]] == ["rendered", "sent"]
    assert view.by_service["emailer"][0].pod == "cc-121-emailer-7d9f-abcde"


def test_a_hit_without_kubernetes_fields_is_kept_as_unknown() -> None:
    response = _response([_hit("2026-11-25T09:59:00Z", None, "orphan line")], total=1)

    view = render(LogQuery(), response, ServiceMap.load(), now=NOW)

    assert [ln.message for ln in view.by_service["unknown"]] == ["orphan line"]


def test_discover_link_reproduces_the_query() -> None:
    q = LogQuery(services=["notification"], correlation_id="abc-123", last_minutes=30)

    link = dashboards_link(q, ServiceMap.load(), now=NOW)
    decoded = unquote(link)

    assert link.startswith(
        "https://3165-us-1-pp-alb-new-34854231.us-east-1.elb.amazonaws.com/_dashboards"
        "/app/data-explorer/discover#",
    )
    assert "indexPattern:f1f74fb0-b0c8-11f0-9cb6-f94998f6020a" in decoded
    assert "time:(from:'2026-11-25T09:30:00Z',to:'2026-11-25T10:00:00Z')" in decoded
    assert "language:kuery" in decoded
    assert 'kubernetes.deployment.name:"cc-031-mt-notification-service-preprod"' in decoded
    assert 'message:"abc-123"' in decoded
    assert " " not in link


def test_discover_link_matches_text_words_in_any_order() -> None:
    q = LogQuery(services=["emailer"], text="missing template")

    decoded = unquote(dashboards_link(q, ServiceMap.load(), now=NOW))

    assert "message:missing and message:template" in decoded


# --- Event joining: the notification service splits one event over many documents ---
# Lines and offsets copied from live pre-prod, 2026-11-26 (pod ...-8s77v).

NOTIF = "cc-031-mt-notification-service-preprod"
FILE = "/var/log/pods/preprod_cc-031-mt-notification-service-preprod-8s77v/app/0.log"
TS = "2026-11-26T11:10:09.828Z"

FIRST_EVENT = [
    (9803471, "{"),
    (9803513, "  context: {"),
    (9803710, "    correlationId: '7d8b2dae-9af7-4bf0-b882-5d4f4c2e2d1d',"),
    (9803977, "  },"),
    (9804337, "  message: 'Dispatch engine message received',"),
    (9804642, "}"),
]
ACCESS_LINE = (9804660, '::ffff:10.62.150.63 - - "GET /api/v1/preferences/me HTTP/1.1" 200')
SECOND_EVENT = [
    (9804684, "{"),
    (9804726, "  context: {"),
    (9805084, "    correlationId: '7d8b2dae-9af7-4bf0-b882-5d4f4c2e2d1d'"),
    (9805182, "  },"),
    (9805488, "  level: 'info',"),
    (9805545, "  message: 'Dispatch pipeline started',"),
    (9805844, "}"),
]


def _line(offset: int, message: str, ts: str = TS) -> dict[str, Any]:
    return {
        "_source": {
            "@timestamp": ts,
            "message": message,
            "kubernetes": {"deployment": {"name": NOTIF}, "pod": {"name": f"{NOTIF}-6f7d-8s77v"}},
            "log": {"offset": offset, "file": {"path": FILE}},
        },
    }


def _neighbours(lines: list[tuple[int, str]]) -> dict[str, Any]:
    return _response([_line(o, m) for o, m in lines], total=len(lines))


def _joined(lines: list[tuple[int, str]]) -> str:
    return "\n".join(m for _, m in lines)


def test_a_hit_inside_a_split_event_shows_the_whole_event() -> None:
    hit = _line(*SECOND_EVENT[2])
    around = _neighbours([*FIRST_EVENT, ACCESS_LINE, *SECOND_EVENT])

    view = render(
        LogQuery(services=["notification"]),
        _response([hit], total=1),
        ServiceMap.load(),
        now=NOW,
        neighbours=around,
    )

    assert [ln.message for ln in view.by_service["notification"]] == [_joined(SECOND_EVENT)]


def test_two_hits_in_one_event_show_it_once() -> None:
    hits = [_line(*SECOND_EVENT[5]), _line(*SECOND_EVENT[2])]
    around = _neighbours([*FIRST_EVENT, ACCESS_LINE, *SECOND_EVENT])

    view = render(
        LogQuery(services=["notification"]),
        _response(hits, total=2),
        ServiceMap.load(),
        now=NOW,
        neighbours=around,
    )

    assert [ln.message for ln in view.by_service["notification"]] == [_joined(SECOND_EVENT)]


# --- Several filters on a split service: the search asks by the id alone, so the
# rebuilt event must meet every other filter. Shape from live pre-prod, 2026-11-27.

CORR = "7d8b2dae-9af7-4bf0-b882-5d4f4c2e2d1d"
ERROR_EVENT = [
    (9806000, "{"),
    (9806042, "  context: {"),
    (9806100, f"    correlationId: '{CORR}',"),
    (9806200, "    error: 'Dispatch failed for triggers: B-4'"),
    (9806300, "  },"),
    (9806400, "  level: 'error',"),
    (9806500, "  message: 'Dispatch pipeline failed',"),
    (9806600, "}"),
]


def test_a_split_event_is_shown_only_when_the_whole_event_meets_every_filter() -> None:
    q = LogQuery(services=["notification"], correlation_id=CORR, level="error", text="failed B-4")
    hits = [_line(*SECOND_EVENT[2]), _line(*ERROR_EVENT[2])]
    around = _neighbours([*SECOND_EVENT, *ERROR_EVENT])

    view = render(q, _response(hits, total=2), ServiceMap.load(), now=NOW, neighbours=around)

    assert [ln.message for ln in view.by_service["notification"]] == [_joined(ERROR_EVENT)]
    # Every matching document was fetched, so the one event kept is the whole answer.
    assert view.total == 1


def test_a_split_hit_without_its_event_must_meet_every_filter_by_itself() -> None:
    q = LogQuery(services=["notification"], correlation_id=CORR, level="error")

    view = render(q, _response([_line(*ERROR_EVENT[2])], total=1), ServiceMap.load(), now=NOW)

    assert view.by_service == {}
