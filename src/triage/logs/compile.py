"""Compile a LogQuery into an OpenSearch request. Pure: no I/O."""

from __future__ import annotations

import re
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
# All lines of one split event share a log file and one millisecond (none of 524
# live events spanned more than 1 ms). A wider window sweeps in bursts of other events.
NEIGHBOUR_WINDOW = timedelta(milliseconds=2)
# The cluster's default result window: one request returns at most this many lines.
NEIGHBOUR_SIZE = 10000

# How each logger writes a level inside the JSON line. pino uses numbers
# (fatal 60, error 50, warn 40, info 30, debug 20); the others use the word.
# A level means "this severity or worse".
_SEVERITY = ["error", "warn", "info", "debug"]
_PINO = {"error": [50, 60], "warn": [40], "info": [30], "debug": [20]}


def level_phrases(level: str, loggers: set[str]) -> list[str]:
    """The phrases that mean "this severity or worse" in the given loggers' lines.

    @param level - Minimum severity: error, warn, info, debug
    @param loggers - Logger names from the service map, e.g. {"pino", "winston"}
    @returns Phrases to match in `message`; any one of them is enough
    """
    wanted = _SEVERITY[: _SEVERITY.index(level) + 1]
    phrases: list[str] = []
    for lv in wanted:
        if "pino" in loggers:
            phrases += [f'"level":{n}' for n in _PINO[lv]]
        if loggers - {"pino"}:
            phrases.append(f'"level":"{lv}"')
    return phrases


def _level(level: str, loggers: set[str]) -> dict[str, Any]:
    should = [{"match_phrase": {"message": p}} for p in level_phrases(level, loggers)]
    return {"bool": {"should": should, "minimum_should_match": 1}}


def _words(text: str) -> dict[str, Any]:
    # All words, any order: people describe a log line, they do not quote it.
    return {"match": {"message": {"query": text, "operator": "and"}}}


def _conditions(q: LogQuery, loggers: set[str]) -> list[dict[str, Any]]:
    conditions = [_level(q.level, loggers)] if q.level else []
    conditions += [{"match_phrase": {"message": p}} for p in q.phrases()]
    if q.text:
        conditions.append(_words(q.text))
    return conditions


def _most_selective(q: LogQuery, loggers: set[str]) -> dict[str, Any]:
    if q.phrases():
        return {"match_phrase": {"message": q.phrases()[0]}}
    if q.text:
        return _words(q.text)
    assert q.level is not None
    return _level(q.level, loggers)


_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _has_phrase(tokens: list[str], phrase: str) -> bool:
    wanted = _tokens(phrase)
    n = len(wanted)
    return any(tokens[i : i + n] == wanted for i in range(len(tokens) - n + 1))


def event_matches(message: str, q: LogQuery, logger: str) -> bool:
    """Whether a whole event meets every filter on `message`, read as the cluster reads it.

    A split service is searched by one filter only (its lines are separate
    documents), so the rebuilt event is checked here against the rest. Words are
    lower-cased runs of letters and digits, close to the cluster's analyzer.

    @param message - The event's text (a rebuilt event, or a single line)
    @param q - The query
    @param logger - The service's logger name, for the level format
    @returns True when the level, every id and every word of `text` are present
    """
    tokens = _tokens(message)
    if q.level and not any(_has_phrase(tokens, p) for p in level_phrases(q.level, {logger})):
        return False
    if not all(_has_phrase(tokens, p) for p in q.phrases()):
        return False
    return not q.text or set(_tokens(q.text)) <= set(tokens)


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
    indices: list[str] = []
    for s in services:
        indices += [i for i in smap.services[s].indices if i not in indices]

    def deployments(names: list[str]) -> dict[str, Any]:
        return {"terms": {DEPLOYMENT_FIELD: [smap.deployment(s, q.env) for s in names]}}

    def loggers(names: list[str]) -> set[str]:
        return {smap.services[s].logger for s in names}

    start, end = q.window(now)
    window = {"range": {"@timestamp": {"gte": iso(start), "lte": iso(end)}}}
    conditions = _conditions(q, loggers(services))
    split = [s for s in services if smap.services[s].multiline]
    whole = [s for s in services if s not in split]
    if len(conditions) < 2 or not split:
        filters = [deployments(services), window, *conditions]
    else:
        # A split service's filters sit on different documents of one event: ask by
        # the most selective one; the renderer checks the rest on the rebuilt event.
        branches = [[deployments(whole), *_conditions(q, loggers(whole))]] if whole else []
        branches.append([deployments(split), _most_selective(q, loggers(split))])
        should = [{"bool": {"filter": b}} for b in branches]
        filters = [window, {"bool": {"should": should, "minimum_should_match": 1}}]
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
