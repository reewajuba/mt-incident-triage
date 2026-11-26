"""Seam: LogQuery + service map -> index list + OpenSearch body.

Expected values come from the live cluster checks of 2026-11-24 and the
`service=` lines in mt-build-deployment, not from the compiler's own logic.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from triage.logs import LogQuery, ServiceMap, UnknownServiceError, compile_query

NOW = datetime(2026, 11, 25, 10, 0, 0, tzinfo=UTC)


def _filters(body: dict) -> list[dict]:
    return body["query"]["bool"]["filter"]


def test_notification_preprod_last_15_minutes() -> None:
    smap = ServiceMap.load()
    q = LogQuery(env="preprod", services=["notification"], last_minutes=15)

    compiled = compile_query(q, smap, now=NOW)

    assert compiled.indices == ["mtf-authorizer-app-*"]
    filters = _filters(compiled.body)
    assert {
        "terms": {
            "kubernetes.deployment.name.keyword": ["cc-031-mt-notification-service-preprod"],
        },
    } in filters
    assert {
        "range": {
            "@timestamp": {"gte": "2026-11-25T09:45:00Z", "lte": "2026-11-25T10:00:00Z"},
        },
    } in filters


def test_correlation_id_is_a_phrase_and_text_is_words() -> None:
    q = LogQuery(
        env="preprod",
        services=["audit-log-resolver"],
        correlation_id="3f2a9c1e-77b0-4d2e-9a51-0c6e8d1b2f44",
        text="csv",
        last_minutes=60,
    )

    compiled = compile_query(q, ServiceMap.load(), now=NOW)

    assert compiled.indices == ["telegraf-*"]
    filters = _filters(compiled.body)
    assert {
        "terms": {
            "kubernetes.deployment.name.keyword": ["cc-031-mt-audit-log-resolver-service-preprod"],
        },
    } in filters
    assert {"match_phrase": {"message": "3f2a9c1e-77b0-4d2e-9a51-0c6e8d1b2f44"}} in filters
    assert {"match": {"message": {"query": "csv", "operator": "and"}}} in filters


def test_text_matches_all_its_words_in_any_order() -> None:
    # Live 2026-11-26: the user's "missing template" must find "Template missing for templateKey".
    q = LogQuery(services=["emailer"], text="missing template")

    filters = _filters(compile_query(q, ServiceMap.load(), now=NOW).body)

    assert {"match": {"message": {"query": "missing template", "operator": "and"}}} in filters
    assert not any(
        "match_phrase" in f and f["match_phrase"]["message"] == "missing template" for f in filters
    )


def test_limit_and_order_become_size_and_sort() -> None:
    q = LogQuery(services=["emailer"], limit=40, newest_first=False)

    body = compile_query(q, ServiceMap.load(), now=NOW).body

    assert body["size"] == 40
    assert body["sort"] == [{"@timestamp": {"order": "asc"}}]
    assert body["track_total_hits"] is True


def _should(body: dict) -> list[dict]:
    clauses = [c for c in _filters(body) if "bool" in c]
    assert len(clauses) == 1
    assert clauses[0]["bool"]["minimum_should_match"] == 1
    return clauses[0]["bool"]["should"]


def test_level_error_uses_each_loggers_own_format() -> None:
    # pino writes numeric levels (error=50, fatal=60); winston writes the word.
    q = LogQuery(services=["resolver", "notification"], level="error")

    should = _should(compile_query(q, ServiceMap.load(), now=NOW).body)

    assert {"match_phrase": {"message": '"level":50'}} in should
    assert {"match_phrase": {"message": '"level":60'}} in should
    assert {"match_phrase": {"message": '"level":"error"'}} in should


def test_absolute_window_replaces_last_minutes() -> None:
    q = LogQuery(
        services=["notification"],
        start=datetime(2026, 11, 20, 8, 0, tzinfo=UTC),
        end=datetime(2026, 11, 20, 8, 30, tzinfo=UTC),
    )

    filters = _filters(compile_query(q, ServiceMap.load(), now=NOW).body)

    assert {
        "range": {
            "@timestamp": {"gte": "2026-11-20T08:00:00Z", "lte": "2026-11-20T08:30:00Z"},
        },
    } in filters


def test_end_before_start_is_rejected() -> None:
    with pytest.raises(ValidationError):
        LogQuery(
            start=datetime(2026, 11, 20, 9, 0, tzinfo=UTC),
            end=datetime(2026, 11, 20, 8, 0, tzinfo=UTC),
        )


def test_service_without_deployment_in_env_names_the_envs_it_has() -> None:
    q = LogQuery(env="everest", services=["emailer"])

    with pytest.raises(UnknownServiceError, match="preprod, qa"):
        compile_query(q, ServiceMap.load(), now=NOW)


def test_unknown_service_names_the_known_ones() -> None:
    q = LogQuery(services=["billing"])

    with pytest.raises(UnknownServiceError, match="notification"):
        compile_query(q, ServiceMap.load(), now=NOW)


def test_only_the_shown_fields_are_fetched() -> None:
    body = compile_query(LogQuery(services=["emailer"]), ServiceMap.load(), now=NOW).body

    assert sorted(body["_source"]) == [
        "@timestamp",
        "kubernetes.deployment.name",
        "kubernetes.namespace",
        "kubernetes.pod.name",
        "message",
    ]
