"""Timelines: the log lines of one trace, one Timeline per correlation id, oldest first."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from triage.logs.digest import read_line
from triage.logs.query import LogQuery
from triage.logs.render import LogLine, LogView
from triage.logs.runner import LogSearch
from triage.logs.services import ServiceMap

# Trace context is propagated through RabbitMQ (measured 2026-11-29): one trace_id
# spans mtconnect-api, resolver, notification and emailer.
_TRACE_ID = re.compile(r"trace_id[\"']?\s*[:=]\s*[\"']?([0-9a-f]{32})")
# The resolver names the Operation of the event it received.
_OPERATION = re.compile(r"sourceOperation[\"']?\s*:\s*[\"'](\w+)[\"']")
# The emailer names the template: "templateKey: en_notifX" or "template: enNotifX".
_TEMPLATE = re.compile(r"\btemplate(?:Key)?:\s*([A-Za-z_]+)")
# The notification service names the trigger row it runs: triggerCode: 'B-2'.
_TRIGGER = re.compile(r"triggerCode[\"']?\s*:\s*[\"']([A-Z]+-\d+\w*)[\"']")
# The locale prefix the emailer adds to the catalog's template key.
_LOCALE = re.compile(r"^[a-z]{2}(?:_(?=[a-z])|(?=[A-Z]))")
MAX_TRACES = 3
ANCHOR_LIMIT = 200
TRACE_LIMIT = 500

# Upstream first. Lines in the same millisecond are ordered by where their service
# sits in the notification pipeline, not by the order a search returned them.
PIPELINE = ["mtconnect-api", "resolver", "notification", "emailer"]


@dataclass(frozen=True)
class Entry:
    """One log line on a Timeline."""

    timestamp: str
    service: str
    headline: str
    level: str
    ref: str
    hop: str = ""


@dataclass
class Timeline:
    """The observed lines for one correlation id within one trace, oldest first."""

    trace_id: str
    correlation_id: str
    entries: list[Entry] = field(default_factory=list)
    operation: str = ""
    template: str = ""  # the catalog's template key, locale prefix removed
    triggers: list[str] = field(default_factory=list)  # trigger codes, e.g. "B-2"
    notes: list[str] = field(default_factory=list)  # what was not read, shown with it

    @property
    def hops(self) -> list[str]:
        """The Hops this Timeline reached, in the order they were first seen."""
        reached: list[str] = []
        for e in self.entries:
            if e.hop and e.hop not in reached:
                reached.append(e.hop)
        return reached


def _order(line: LogLine) -> tuple[str, int]:
    rank = PIPELINE.index(line.service) if line.service in PIPELINE else len(PIPELINE)
    return line.timestamp, rank


def _fill_from_neighbours(services: list[str], ids: list[str]) -> list[str]:
    """A line without a correlation id takes the one of the line before it from the same
    service, else of the line after it. Services log many lines per event; only some name it.
    """
    filled = list(ids)
    for order in (range(len(ids)), reversed(range(len(ids)))):
        last: dict[str, str] = {}
        for i in order:
            if filled[i]:
                last[services[i]] = filled[i]
            elif services[i] in last:
                filled[i] = last[services[i]]
    return filled


def build_timelines(
    lines: list[LogLine],
    trace_id: str,
    smap: ServiceMap | None = None,
) -> list[Timeline]:
    """Split the lines of one trace into Timelines, one per correlation id.

    @param lines - The trace's log lines, in any order (rebuilt events count as one line)
    @param trace_id - The trace they belong to
    @param smap - The service map; with it, lines that prove a Hop are labelled
    @returns Timelines ordered by their first line, each oldest first
    """
    ordered = sorted(lines, key=_order)
    fields = [read_line(line.message) for line in ordered]
    ids = _fill_from_neighbours(
        [line.service for line in ordered],
        [f.correlation_id for f in fields],
    )
    timelines: dict[str, Timeline] = {}
    for line, f, correlation_id in zip(ordered, fields, ids, strict=True):
        timeline = timelines.setdefault(
            correlation_id,
            Timeline(trace_id=trace_id, correlation_id=correlation_id),
        )
        if not timeline.operation and (m := _OPERATION.search(line.message)):
            timeline.operation = m.group(1)
        if not timeline.template and line.service == "emailer":
            timeline.template = _template(f.headline)
        codes = _TRIGGER.findall(line.message)
        for code in codes:
            if code not in timeline.triggers:
                timeline.triggers.append(code)
        hop = _hop(smap, line.service, f.headline)
        # Pre-prod's scheduled runs log no "Dispatch engine message received" (29 Nov);
        # a trigger code exists only once the message was routed to a trigger row.
        if (
            not hop
            and smap is not None
            and codes
            and line.service == "notification"
            and "DISPATCH_INBOUND" not in timeline.hops
        ):
            hop = "DISPATCH_INBOUND"
        timeline.entries.append(
            Entry(
                timestamp=line.timestamp,
                service=line.service,
                headline=f.headline,
                level=f.level,
                ref=line.ref,
                hop=hop,
            ),
        )
    return list(timelines.values())


def _template(headline: str) -> str:
    m = _TEMPLATE.search(headline)
    if not m:
        return ""
    key = _LOCALE.sub("", m.group(1))
    return key[:1].lower() + key[1:]


def _hop(smap: ServiceMap | None, service: str, headline: str) -> str:
    svc = smap.services.get(service) if smap else None
    return svc.hop_of(headline) if svc else ""


def _lines(view: LogView) -> list[LogLine]:
    return [line for group in view.by_service.values() for line in group]


def _trace_ids(lines: list[LogLine]) -> list[str]:
    found: list[str] = []
    for line in sorted(lines, key=_order):
        m = _TRACE_ID.search(line.message)
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found


def find_timelines(
    search: LogSearch,
    *,
    correlation_id: str | None = None,
    trace_id: str | None = None,
    text: str | None = None,
    env: str = "preprod",
    last_minutes: int | None = 1440,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[Timeline]:
    """Find the Timelines of a correlation id or a trace, across every service.

    From a correlation id: its lines name the trace(s) it ran in; every line of those
    traces is fetched, so the answer also shows the other events of the same trace (a
    request and its later completion). With no trace_id on its lines, the correlation
    id's own lines are the Timeline.

    @param search - The read-only log search
    @param correlation_id - Correlation id to start from
    @param trace_id - Or a trace to show directly
    @param text - A phrase the starting lines must hold (e.g. a trigger code): a
        scheduled run shares one correlation id across many events and traces
    @param env - Environment
    @param last_minutes - Relative window ending now (ignored when start is set)
    @param start - Absolute window start, UTC
    @param end - Absolute window end, UTC
    @returns Timelines ordered by their first line; empty when nothing matched
    @raises ValueError - Neither a correlation id nor a trace_id was given
    """
    if not (correlation_id or trace_id):
        raise ValueError("give a correlation id or a trace_id")

    def oldest_first(**filters: str | int | list[str]) -> LogView:
        q = LogQuery.model_validate(
            {
                "env": env,
                "last_minutes": last_minutes,
                "start": start,
                "end": end,
                "newest_first": False,
                **filters,
            },
        )
        return search.run(q)

    traces = [trace_id] if trace_id else []
    more_traces = 0
    if correlation_id and not trace_id:
        filters: dict[str, str | int] = {"correlation_id": correlation_id, "limit": ANCHOR_LIMIT}
        if text:
            filters["text"] = text
        anchor = _lines(oldest_first(**filters))
        # The search matches the phrase's words in any order; follow only the traces of
        # lines that hold the phrase itself.
        holding = [ln for ln in anchor if text.lower() in ln.message.lower()] if text else anchor
        found = _trace_ids(holding)
        traces, more_traces = found[:MAX_TRACES], max(0, len(found) - MAX_TRACES)
        if not traces:
            return build_timelines(anchor, "", search.smap) if anchor else []
    # One search per service: a scheduled run's resolver logs thousands of lines first,
    # and a single capped search would never reach the services after it.
    services = [s for s, svc in search.smap.services.items() if env in svc.deployments]
    timelines: list[Timeline] = []
    for tid in traces:
        lines: list[LogLine] = []
        cut: list[str] = []
        for service in services:
            view = oldest_first(text=tid, services=[service], limit=TRACE_LIMIT)
            lines += _lines(view)
            if view.total > TRACE_LIMIT:
                cut.append(f"{service} {view.total}")
        built = build_timelines(lines, tid, search.smap)
        if cut:
            for t in built:
                t.notes.append(
                    f"trace has more than {TRACE_LIMIT} lines in {', '.join(cut)}; only the "
                    f"first {TRACE_LIMIT} of each were read, so a Gap may be a line not fetched",
                )
        timelines += built
    if more_traces:
        for t in timelines:
            t.notes.append(
                f"{more_traces} more trace(s) name this id and were not read; "
                "narrow with text (e.g. a trigger code) to reach another",
            )
    return sorted(timelines, key=lambda t: t.entries[0].timestamp)


def format_timelines(
    timelines: list[Timeline],
    *,
    asked: str = "",
    window: tuple[str, str] = ("", ""),
    diagnose: Callable[[Timeline], str] | None = None,
) -> str:
    """Plain text for the terminal and MCP replies: one block per Timeline.

    @param timelines - From find_timelines
    @param asked - The correlation id the user asked about, marked in the output
    @param window - The searched window (start, end), for the "nothing found" answer
    @param diagnose - Lines to add under each header (Expected chain and Gap)
    @returns The text
    """
    if not timelines:
        span = f" between {window[0]} and {window[1]}" if window[0] else ""
        return (
            f"No lines name {asked or 'this trace'}{span}. Some services log a correlation "
            "id on few lines, so this can mean the id was not logged, not that nothing ran. "
            "Try a wider window or search by user or org id."
        )
    blocks = []
    for t in timelines:
        services: list[str] = []
        for e in t.entries:
            if e.service not in services:
                services.append(e.service)
        first, last = t.entries[0].timestamp, t.entries[-1].timestamp
        mark = "  ← asked" if asked and t.correlation_id == asked else ""
        head = (
            f"Timeline {t.correlation_id or '(no correlation id)'}{mark}\n"
            f"  trace {t.trace_id or '(none found)'} · {len(t.entries)} lines · "
            f"{first[:10]} {first[11:23]} → {last[11:23]} UTC · {' → '.join(services)}\n"
            f"  Hops: {' → '.join(t.hops) or 'none recognised'}"
        )
        head += "".join(f"\n  Note: {note}" for note in t.notes)
        if diagnose is not None:
            head += "\n" + diagnose(t)
        rows = [
            f"  {e.timestamp[11:23]}  {e.service:<13} {e.level:<5} {e.hop:<20} "
            f"{e.headline[:100]}  [{e.ref}]"
            for e in t.entries
        ]
        blocks.append("\n".join([head, *rows]))
    return "\n\n".join(blocks)
