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
