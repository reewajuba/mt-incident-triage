"""LogQuery: the typed form the model fills. Code, not the model, writes the query."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Level = Literal["error", "warn", "info", "debug"]
MAX_WINDOW = timedelta(days=7)


def _utc(ts: datetime) -> datetime:
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)


class LogQuery(BaseModel):
    """A read-only request for log lines."""

    model_config = ConfigDict(extra="forbid")

    env: str = Field("preprod", description="Environment, e.g. preprod, qa, everest")
    services: list[str] = Field(
        default_factory=list,
        description="Service names or aliases; empty means every known service",
    )
    last_minutes: int | None = Field(
        15,
        ge=1,
        le=10080,
        description="Relative window ending now (max 7 days)",
    )
    start: datetime | None = Field(None, description="Absolute window start, UTC ISO 8601")
    end: datetime | None = Field(None, description="Absolute window end, UTC ISO 8601; default now")
    level: Level | None = Field(None, description="Minimum severity: error, warn, info, debug")
    correlation_id: str | None = Field(None, description="Correlation id, matched in the message")
    trace_id: str | None = Field(None, description="OpenTelemetry trace_id, matched in the message")
    user_id: str | None = Field(None, description="User id, matched in the message")
    org_id: str | None = Field(None, description="Org/customer id, matched in the message")
    operation: str | None = Field(None, description="GraphQL Operation, e.g. createPrivateTags")
    text: str | None = Field(None, description="Any other phrase the message must contain")
    limit: int = Field(100, ge=1, le=500, description="Maximum lines returned")
    newest_first: bool = Field(
        True,
        description="True: the latest lines; False: the earliest lines (for a Timeline)",
    )

    @model_validator(mode="after")
    def _window_is_sane(self) -> LogQuery:
        if self.start and self.end:
            if self.end <= self.start:
                raise ValueError("end must be after start")
            if self.end - self.start > MAX_WINDOW:
                raise ValueError("window is longer than 7 days")
        return self

    def window(self, now: datetime) -> tuple[datetime, datetime]:
        """Return the (start, end) of the search window. Naive times are read as UTC.

        @param now - Current UTC time
        @returns Start and end, both timezone-aware UTC
        """
        end = _utc(self.end) if self.end else now
        start = _utc(self.start) if self.start else end - timedelta(minutes=self.last_minutes or 15)
        return start, end

    def phrases(self) -> list[str]:
        """Return the ids that must appear as exact phrases in `message` (not `text`)."""
        values = [self.correlation_id, self.trace_id, self.user_id, self.org_id, self.operation]
        return [v for v in values if v]
