"""One answer to "where did this event stop?": its Timelines, Expected chain and Gaps.

The CLI, the MCP server, the gap eval and the triage graph all ask it the same way.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from triage.catalog.models import Catalog
from triage.diagnosis.gap import ExpectedChain, Gap, chain_for, describe, find_gap
from triage.evidence.redact import redact, redact_timelines
from triage.logs.compile import iso
from triage.logs.query import LogQuery
from triage.logs.runner import LogSearch
from triage.logs.timeline import Timeline, find_timelines, format_timelines


@dataclass(frozen=True)
class Diagnosis:
    """The Expected chain and Gaps of one Timeline."""

    timeline: Timeline
    chain: ExpectedChain | None
    source: str  # where the chain came from: Operation, trigger code or template
    gaps: list[Gap]


@dataclass
class TimelineAnswer:
    """The Timelines found for one correlation id or trace_id, with the searched window."""

    timelines: list[Timeline]
    catalog: Catalog | None
    asked: str
    window: tuple[str, str]

    def text(self, *, redacted: bool = False) -> str:
        """The answer as text, one block per Timeline with its chain and Gaps.

        @param redacted - Mask secrets (for anything a model reads)
        @returns The text
        """
        timelines = redact_timelines(self.timelines) if redacted else self.timelines
        out = format_timelines(
            timelines,
            asked=self.asked,
            window=self.window,
            diagnose=lambda t: describe(t, self.catalog),
        )
        return redact(out) if redacted else out

    def asked_timeline(self, trigger: str | None = None) -> Timeline | None:
        """The Timeline of the asked correlation id (else the first), narrowed by trigger.

        A scheduled run shares one correlation id across many events; the trigger code
        says which event is meant.

        @param trigger - A trigger code the Timeline must name, e.g. "B-2"
        @returns The Timeline, or None when none matches
        """
        found = [t for t in self.timelines if t.correlation_id == self.asked] or self.timelines
        if trigger:
            found = [t for t in found if trigger in t.triggers]
        return found[0] if found else None

    def diagnose(self, timeline: Timeline) -> Diagnosis:
        """Expected chain and Gaps of one Timeline of this answer.

        @param timeline - One of `timelines`
        @returns Its Diagnosis; no chain means no Gaps
        """
        chain, source = chain_for(timeline, self.catalog)
        gaps = find_gap(timeline, chain) if chain is not None else []
        return Diagnosis(timeline=timeline, chain=chain, source=source, gaps=gaps)


def answer_timeline(
    search: LogSearch,
    catalog: Catalog | None,
    *,
    correlation_id: str | None = None,
    trace_id: str | None = None,
    text: str | None = None,
    env: str = "preprod",
    last_minutes: int | None = 1440,
    start: datetime | None = None,
    end: datetime | None = None,
    now: datetime | None = None,
) -> TimelineAnswer:
    """Find the Timelines of a correlation id or trace_id and keep what explains them.

    @param search - The read-only log search
    @param catalog - The operation catalog, or None when none is built
    @param correlation_id - Correlation id to start from
    @param trace_id - Or a trace to show directly
    @param text - A phrase the starting lines must hold (e.g. a trigger code)
    @param env - Environment
    @param last_minutes - Relative window ending now (ignored when start is set)
    @param start - Absolute window start, UTC
    @param end - Absolute window end, UTC
    @param now - Current UTC time, for a relative window
    @returns The answer; its timelines are empty when nothing matched
    @raises ValidationError - The window is not valid
    @raises ValueError - Neither a correlation id nor a trace_id was given
    """
    window = LogQuery.model_validate(
        {"env": env, "last_minutes": last_minutes, "start": start, "end": end},
    )
    timelines = find_timelines(
        search,
        correlation_id=correlation_id,
        trace_id=trace_id,
        text=text,
        env=env,
        last_minutes=window.last_minutes,
        start=start,
        end=end,
    )
    since, until = window.window(now or datetime.now(UTC))
    return TimelineAnswer(
        timelines=timelines,
        catalog=catalog,
        asked=correlation_id or "",
        window=(iso(since), iso(until)),
    )
