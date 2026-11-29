"""Turn an OpenSearch response into lines per service, in time order, plus a Discover link."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from triage.logs.compile import event_matches, iso, level_phrases
from triage.logs.query import LogQuery
from triage.logs.services import ServiceMap


@dataclass(frozen=True)
class LogLine:
    """One log line as shown to a person."""

    timestamp: str
    service: str
    deployment: str
    pod: str
    message: str
    ref: str = ""  # "<index>/<document id>" of the hit, to point at the exact line


@dataclass
class LogView:
    """The answer to one LogQuery."""

    query: LogQuery
    total: int
    link: str
    window: tuple[str, str]
    by_service: dict[str, list[LogLine]] = field(default_factory=dict)
    snapshot: Path | None = None

    @property
    def shown(self) -> int:
        """Number of lines returned (at most the query's limit)."""
        return sum(len(v) for v in self.by_service.values())


def _get(source: dict[str, Any], dotted: str) -> str:
    node: Any = source
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return ""
        node = node[part]
    return str(node)


def _by_file(neighbours: dict[str, Any] | None) -> dict[str, list[tuple[int, str]]]:
    files: dict[str, list[tuple[int, str]]] = {}
    for hit in (neighbours or {}).get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        path, offset = _get(src, "log.file.path"), _get(src, "log.offset")
        if path and offset:
            files.setdefault(path, []).append((int(offset), _get(src, "message")))
    for lines in files.values():
        lines.sort()
    return files


def _event(lines: list[tuple[int, str]], offset: int) -> list[tuple[int, str]] | None:
    """The lines from the bare '{' before `offset` to the bare '}' after it.

    None when the line is not inside an event: a brace on the wrong side comes
    first, or the neighbours end before a brace is found.
    """
    at = next((i for i, (o, _) in enumerate(lines) if o == offset), None)
    if at is None:
        return None
    start = at
    while lines[start][1].rstrip() != "{":
        if start < at and lines[start][1].rstrip() == "}":
            return None
        start -= 1
        if start < 0:
            return None
    end = at
    while lines[end][1].rstrip() != "}":
        if end > at and lines[end][1].rstrip() == "{":
            return None
        end += 1
        if end == len(lines):
            return None
    return lines[start : end + 1]


def render(
    q: LogQuery,
    response: dict[str, Any],
    smap: ServiceMap,
    *,
    now: datetime,
    neighbours: dict[str, Any] | None = None,
) -> LogView:
    """Group the hits per service, each in ascending time order.

    Services are ordered by their first line, so the groups read as a Timeline.
    A hit inside an event that the service split over many lines is replaced by
    the whole event, rebuilt from `neighbours`, and kept only if that event meets
    every filter (the search could ask a split service by one filter only).

    @param q - The query that produced the response
    @param response - Raw `_search` response
    @param smap - The service map (deployment -> service name)
    @param now - Current UTC time, for the link's window
    @param neighbours - Raw `_search` response of the lines around split hits
    @returns The view
    """
    by_deployment = {
        d: name for name, svc in smap.services.items() for d in svc.deployments.values()
    }
    files = _by_file(neighbours)
    seen: set[tuple[str, int]] = set()
    lines: list[LogLine] = []
    hits = response.get("hits", {}).get("hits", [])
    total = int(response.get("hits", {}).get("total", {}).get("value", len(hits)))
    dropped = False
    for hit in hits:
        src = hit.get("_source", {})
        deployment = _get(src, "kubernetes.deployment.name")
        service = by_deployment.get(deployment, deployment or "unknown")
        message = _get(src, "message")
        path, offset = _get(src, "log.file.path"), _get(src, "log.offset")
        event = _event(files[path], int(offset)) if path in files and offset else None
        if event is not None:
            if (path, event[0][0]) in seen:
                continue
            seen.add((path, event[0][0]))
            message = "\n".join(m for _, m in event)
        svc = smap.services.get(service)
        if svc is not None and svc.multiline and not event_matches(message, q, svc.logger):
            dropped = True
            continue
        lines.append(
            LogLine(
                timestamp=_get(src, "@timestamp"),
                service=service,
                deployment=deployment,
                pod=_get(src, "kubernetes.pod.name"),
                message=message,
                ref=f"{hit.get('_index', '')}/{hit.get('_id', '')}",
            ),
        )
    lines.sort(key=lambda ln: ln.timestamp)

    start, end = q.window(now)
    # The cluster's total counts documents that met the one filter it was asked;
    # once every one of them was checked here, what was kept is the whole answer.
    if dropped and len(hits) >= total:
        total = len(lines)
    view = LogView(
        query=q,
        total=total,
        link=dashboards_link(q, smap, now=now),
        window=(iso(start), iso(end)),
    )
    for ln in lines:
        view.by_service.setdefault(ln.service, []).append(ln)
    return view


def _kql_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _kql_word(word: str) -> str:
    return word if re.fullmatch(r"[A-Za-z0-9._-]+", word) else _kql_string(word)


def _rison_string(value: str) -> str:
    return "'" + value.replace("!", "!!").replace("'", "!'") + "'"


def kql(q: LogQuery, smap: ServiceMap) -> str:
    """The same filter as the compiled query, in Dashboards' KQL.

    @param q - The query
    @param smap - The service map
    @returns A KQL string
    """
    services = [smap.resolve(s) for s in q.services] or sorted(smap.services)
    deps = [_kql_string(smap.deployment(s, q.env)) for s in services]
    dep = deps[0] if len(deps) == 1 else "(" + " or ".join(deps) + ")"
    parts = [f"kubernetes.deployment.name:{dep}"]
    if q.level:
        loggers = {smap.services[s].logger for s in services}
        levels = [f"message:{_kql_string(p)}" for p in level_phrases(q.level, loggers)]
        parts.append("(" + " or ".join(levels) + ")")
    parts += [f"message:{_kql_string(p)}" for p in q.phrases()]
    if q.text:
        parts += [f"message:{_kql_word(w)}" for w in q.text.split()]
    return " and ".join(parts)


def dashboards_link(q: LogQuery, smap: ServiceMap, *, now: datetime) -> str:
    """A Discover URL that shows the same lines in Dashboards.

    @param q - The query
    @param smap - The service map (base URL, index pattern)
    @param now - Current UTC time
    @returns The URL
    """
    start, end = q.window(now)
    fragment = (
        "/?_a=(discover:(columns:!(message),isDirty:!f,sort:!()),"
        f"metadata:(indexPattern:{smap.dashboards.index_pattern_id},view:discover))"
        "&_g=(filters:!(),refreshInterval:(pause:!t,value:0),"
        f"time:(from:'{iso(start)}',to:'{iso(end)}'))"
        f"&_q=(filters:!(),query:(language:kuery,query:{_rison_string(kql(q, smap))}))"
    )
    base = smap.dashboards.base_url.rstrip("/")
    return f"{base}/app/data-explorer/discover#{quote(fragment, safe="/?&=(),:!'*-_.~")}"


def format_text(view: LogView, *, width: int = 400) -> str:
    """Plain-text rendering for the terminal and for MCP replies.

    @param view - The view
    @param width - Longest message shown before it is cut
    @returns The text
    """
    start, end = view.window
    out = [f"{view.shown} of {view.total} lines · env {view.query.env} · {start} → {end}"]
    if not view.by_service:
        out.append("No lines matched.")
    for service, lines in view.by_service.items():
        out.append(f"\n── {service} ({len(lines)}) ──")
        for ln in lines:
            msg = ln.message if len(ln.message) <= width else ln.message[:width] + " …"
            pod = ln.pod.rsplit("-", 2)[-2:] if ln.pod else []
            out.append(f"{ln.timestamp[11:23]}  {'-'.join(pod):<16} {msg}")
    out.append(f"\nDashboards: {view.link}")
    if view.snapshot:
        out.append(f"Snapshot: {view.snapshot}")
    return "\n".join(out)
