"""Compile a LogQuery into an OpenSearch request. Pure: no I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from triage.logs.query import LogQuery
from triage.logs.services import ServiceMap

DEPLOYMENT_FIELD = "kubernetes.deployment.name.keyword"
SOURCE_FIELDS = [
    "@timestamp",
    "message",
    "kubernetes.deployment.name",
    "kubernetes.pod.name",
    "kubernetes.namespace",
    "log.file.path",
    "log.offset",
]
FILE_FIELD = "log.file.path.keyword"
# All lines of one split event share a log file and (almost) one millisecond.
NEIGHBOUR_WINDOW = timedelta(milliseconds=50)
NEIGHBOUR_SIZE = 5000

# How each logger writes a level inside the JSON line. pino uses numbers
# (fatal 60, error 50, warn 40, info 30, debug 20); the others use the word.
# A level means "this severity or worse".
_SEVERITY = ["error", "warn", "info", "debug"]
_PINO = {"error": [50, 60], "warn": [40], "info": [30], "debug": [20]}


def level_phrases(level: str, loggers: set[str]) -> list[str]:
    wanted = _SEVERITY[: _SEVERITY.index(level) + 1]
    phrases: list[str] = []
    for lv in wanted:
        if "pino" in loggers:
            phrases += [f'"level":{n}' for n in _PINO[lv]]
        if loggers - {"pino"}:
            phrases.append(f'"level":"{lv}"')
    return phrases


@dataclass(frozen=True)
class CompiledQuery:
    """What to send: the index patterns and the `_search` body."""

    indices: list[str]
    body: dict[str, Any]


def iso(ts: datetime) -> str:
    """Format a UTC time as the cluster and Dashboards expect it."""
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def compile_query(q: LogQuery, smap: ServiceMap, *, now: datetime) -> CompiledQuery:
    """Turn the form into an index list and a `_search` body.

    @param q - The filled form
    @param smap - The service map
    @param now - Current UTC time (injected so the result is deterministic)
    @returns The compiled request
    """
    services = [smap.resolve(s) for s in q.services] or sorted(smap.services)
    deployments = [smap.deployment(s, q.env) for s in services]
    indices: list[str] = []
    for s in services:
        indices += [i for i in smap.services[s].indices if i not in indices]

    start, end = q.window(now)
    filters: list[dict[str, Any]] = [
        {"terms": {DEPLOYMENT_FIELD: deployments}},
        {"range": {"@timestamp": {"gte": iso(start), "lte": iso(end)}}},
    ]
    if q.level:
        loggers = {smap.services[s].logger for s in services}
        should = [{"match_phrase": {"message": p}} for p in level_phrases(q.level, loggers)]
        filters.append({"bool": {"should": should, "minimum_should_match": 1}})
    filters += [{"match_phrase": {"message": p}} for p in q.phrases()]
    if q.text:
        # All words, any order: people describe a log line, they do not quote it.
        filters.append({"match": {"message": {"query": q.text, "operator": "and"}}})
    body: dict[str, Any] = {
        "query": {"bool": {"filter": filters}},
        "size": q.limit,
        "sort": [{"@timestamp": {"order": "desc" if q.newest_first else "asc"}}],
        "track_total_hits": True,
        "_source": SOURCE_FIELDS,
    }
    return CompiledQuery(indices=indices, body=body)


def iso_ms(ts: datetime) -> str:
    """Format a UTC time with milliseconds."""
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def _src(hit: dict[str, Any], dotted: str) -> Any:  # noqa: ANN401 - raw JSON value
    node: Any = hit.get("_source", {})
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def compile_neighbours(hits: list[dict[str, Any]], smap: ServiceMap) -> CompiledQuery | None:
    """Ask for the lines around each hit from a multi-line service.

    @param hits - Raw hits of the main search
    @param smap - The service map (which services are multi-line)
    @returns The request, or None when no hit needs its neighbours
    """
    multiline = {
        d: name
        for name, svc in smap.services.items()
        if svc.multiline
        for d in svc.deployments.values()
    }
    indices: list[str] = []
    should: list[dict[str, Any]] = []
    for hit in hits:
        service = multiline.get(str(_src(hit, "kubernetes.deployment.name")))
        path, ts = _src(hit, "log.file.path"), _src(hit, "@timestamp")
        if service is None or not path or not ts:
            continue
        at = datetime.fromisoformat(str(ts))
        clause = {
            "bool": {
                "filter": [
                    {"term": {FILE_FIELD: path}},
                    {
                        "range": {
                            "@timestamp": {
                                "gte": iso_ms(at - NEIGHBOUR_WINDOW),
                                "lte": iso_ms(at + NEIGHBOUR_WINDOW),
                            },
                        },
                    },
                ],
            },
        }
        if clause not in should:
            should.append(clause)
        indices += [i for i in smap.services[service].indices if i not in indices]
    if not should:
        return None
    body: dict[str, Any] = {
        "query": {"bool": {"should": should, "minimum_should_match": 1}},
        "size": NEIGHBOUR_SIZE,
        "sort": [{FILE_FIELD: "asc"}, {"log.offset": "asc"}],
        "_source": SOURCE_FIELDS,
    }
    return CompiledQuery(indices=indices, body=body)
