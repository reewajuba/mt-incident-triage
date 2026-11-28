"""Seam: LogQuery + service map -> index list + OpenSearch body.

Expected values come from the live cluster checks of 2026-11-24 and the
`service=` lines in mt-build-deployment, not from the compiler's own logic.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from triage.logs import LogQuery, ServiceMap, UnknownServiceError, compile_query
from triage.logs.compile import compile_neighbours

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
    # log.file.path and log.offset place a line inside its log file, to rejoin split events.
    body = compile_query(LogQuery(services=["emailer"]), ServiceMap.load(), now=NOW).body

    assert sorted(body["_source"]) == [
        "@timestamp",
        "kubernetes.deployment.name",
        "kubernetes.namespace",
        "kubernetes.pod.name",
        "log.file.path",
        "log.offset",
        "message",
    ]


# --- Neighbour query: rebuild events the notification service splits over many lines ---
# Shape from live pre-prod lines, 2026-11-26: util.inspect output, one document per
# line, all lines of an event in one log file at one millisecond, ordered by log.offset.
# 2026-11-28: of 524 rebuilt events none spanned more than 1 ms; a 50 ms window
# pulled in 10,000+ lines from a burst of 300 lines/ms and the request was cut off.

NOTIF_FILE = (
    "/var/log/pods/preprod_cc-031-mt-notification-service-preprod-6f7d4549b4-8s77v/app/0.log"
)


def _hit(deployment: str, ts: str, offset: int, path: str = NOTIF_FILE) -> dict:
    return {
        "_source": {
            "@timestamp": ts,
            "message": "    correlationId: '7d8b2dae-9af7-4bf0-b882-5d4f4c2e2d1d'",
            "kubernetes": {"deployment": {"name": deployment}},
            "log": {"offset": offset, "file": {"path": path}},
        },
    }


def test_neighbour_query_reads_the_same_log_file_around_each_hit() -> None:
    hit = _hit("cc-031-mt-notification-service-preprod", "2026-11-26T11:10:09.828Z", 9805084)

    compiled = compile_neighbours([hit], ServiceMap.load())

    assert compiled is not None
    assert compiled.indices == ["mtf-authorizer-app-*"]
    assert compiled.body["query"]["bool"]["should"] == [
        {
            "bool": {
                "filter": [
                    {"term": {"log.file.path.keyword": NOTIF_FILE}},
                    {
                        "range": {
                            "@timestamp": {
                                "gte": "2026-11-26T11:10:09.826Z",
                                "lte": "2026-11-26T11:10:09.830Z",
                            },
                        },
                    },
                ],
            },
        },
    ]
    assert compiled.body["sort"] == [
        {"log.file.path.keyword": "asc"},
        {"log.offset": "asc"},
    ]


def test_hits_from_one_event_ask_once_and_single_line_services_not_at_all() -> None:
    notif = "cc-031-mt-notification-service-preprod"
    hits = [
        _hit(notif, "2026-11-26T11:10:09.828Z", 9803710),
        _hit(notif, "2026-11-26T11:10:09.828Z", 9805084),
        _hit("cc-121-emailer", "2026-11-26T11:10:09.828Z", 120, path="/var/log/pods/emailer/0.log"),
    ]

    compiled = compile_neighbours(hits, ServiceMap.load())

    assert compiled is not None
    assert len(compiled.body["query"]["bool"]["should"]) == 1
    assert compile_neighbours(hits[2:], ServiceMap.load()) is None


# --- Several filters on a split service ---
# Live 2026-11-28: correlation id 661e37f0-… alone found 51 notification lines; with
# level=error, none. `level: 'error'` and `correlationId: '…'` are separate documents
# of one event, and every filter must match within one document.

CORR = "661e37f0-672b-437a-a09e-1856c2e1ee17"
DEPLOYMENT = "kubernetes.deployment.name.keyword"
NOTIF_DEPLOYMENT = {"terms": {DEPLOYMENT: ["cc-031-mt-notification-service-preprod"]}}
EMAILER_DEPLOYMENT = {"terms": {DEPLOYMENT: ["cc-121-emailer"]}}
WINDOW = {"range": {"@timestamp": {"gte": "2026-11-25T09:45:00Z", "lte": "2026-11-25T10:00:00Z"}}}


def test_a_split_service_is_searched_by_its_id_alone() -> None:
    q = LogQuery(services=["notification"], correlation_id=CORR, level="error", text="dispatch")

    filters = _filters(compile_query(q, ServiceMap.load(), now=NOW).body)

    assert filters == [
        WINDOW,
        {
            "bool": {
                "should": [
                    {"bool": {"filter": [NOTIF_DEPLOYMENT, {"match_phrase": {"message": CORR}}]}},
                ],
                "minimum_should_match": 1,
            },
        },
    ]


def test_whole_line_services_keep_every_filter_beside_a_split_one() -> None:
    q = LogQuery(services=["emailer", "notification"], correlation_id=CORR, level="error")

    should = _should(compile_query(q, ServiceMap.load(), now=NOW).body)

    level = {
        "bool": {
            "should": [{"match_phrase": {"message": '"level":"error"'}}],
            "minimum_should_match": 1,
        },
    }
    assert should == [
        {"bool": {"filter": [EMAILER_DEPLOYMENT, level, {"match_phrase": {"message": CORR}}]}},
        {"bool": {"filter": [NOTIF_DEPLOYMENT, {"match_phrase": {"message": CORR}}]}},
    ]


def test_a_split_service_without_an_id_is_searched_by_its_words() -> None:
    q = LogQuery(services=["notification"], level="error", text="dispatch failed")

    should = _should(compile_query(q, ServiceMap.load(), now=NOW).body)

    words = {"match": {"message": {"query": "dispatch failed", "operator": "and"}}}
    assert should == [{"bool": {"filter": [NOTIF_DEPLOYMENT, words]}}]


def test_a_split_service_with_one_filter_is_searched_as_usual() -> None:
    q = LogQuery(services=["notification"], correlation_id=CORR)

    filters = _filters(compile_query(q, ServiceMap.load(), now=NOW).body)

    assert filters == [NOTIF_DEPLOYMENT, WINDOW, {"match_phrase": {"message": CORR}}]
