"""A digest of the lines: one problem per kind of line, largest first.

Plain code, no model. Each line is read the same way whatever wrote it (pino or
mt-logger JSON, util.inspect text), then grouped by service, headline and detail
with ids and numbers masked, so a thousand repeats of one failure read as one.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from itertools import pairwise
from statistics import median
from typing import Any

from triage.logs.render import LogLine, LogView

PINO_LEVELS = {10: "trace", 20: "debug", 30: "info", 40: "warn", 50: "error", 60: "fatal"}
SHOWN_IDS = 10
EXAMPLE_LINES = 80
STACK_FRAMES = 12

_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
# Matches `"correlationId":"…"`, `xCorrelationId: '…'` and mtconnect-api's `Correlation id: …`.
_CORRELATION = re.compile(rf"correlation[-_ ]?id[\"']?\s*[:=]\s*[\"']?({_UUID})", re.IGNORECASE)
_INSPECT_PAIR = re.compile(r"^( +)'?([\w-]+)'?: (.*?),?$")
_MASKS = [
    (re.compile(_UUID), "<id>"),
    (re.compile(r"\b[0-9a-fA-F]{12,}\b"), "<id>"),
    (re.compile(r"\d+"), "<n>"),
]


@dataclass(frozen=True)
class Fields:
    """What one log line says, whatever its format."""

    headline: str
    detail: str = ""
    level: str = ""
    correlation_id: str = ""


@dataclass
class Problem:
    """All lines of one kind: same service, headline and detail."""

    service: str
    headline: str
    detail: str
    lines: list[LogLine] = field(default_factory=list)
    correlation_ids: list[str] = field(default_factory=list)

    @property
    def pods(self) -> set[str]:
        """Pods that wrote these lines."""
        return {ln.pod for ln in self.lines if ln.pod}

    def period(self) -> int | None:
        """Seconds between repeats when the lines come at a steady rate, else None."""
        times = sorted({t for ln in self.lines if (t := _time(ln.timestamp)) is not None})
        if len(times) < 3:
            return None
        gaps = [(b - a).total_seconds() for a, b in pairwise(times)]
        mid = median(gaps)
        if mid < 1 or any(abs(g - mid) > 0.1 * mid for g in gaps):
            return None
        return round(mid)

    def example(self) -> LogLine:
        """The shortest line: usually the one without a payload."""
        return min(self.lines, key=lambda ln: len(ln.message))


def _time(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


def _json(message: str) -> dict[str, Any] | None:
    try:
        obj = json.loads(message)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _inspect(message: str) -> dict[str, Any] | None:
    """util.inspect text as {top-level keys..., "context": {nested keys...}}."""
    lines = message.splitlines()
    if len(lines) < 3 or lines[0].strip() != "{":
        return None
    top: dict[str, Any] = {}
    nested: dict[str, Any] = {}
    for line in lines[1:]:
        m = _INSPECT_PAIR.match(line)
        if not m or m.group(3) in ("{", "["):
            continue
        value = m.group(3)
        if len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1].replace("\\'", "'")
        (top if len(m.group(1)) == 2 else nested).setdefault(m.group(2), value)
    return {**top, "context": nested}


def _text(node: Any, *keys: str) -> str:  # noqa: ANN401 - raw JSON value
    for key in keys:
        value = node.get(key) if isinstance(node, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _level(value: Any) -> str:  # noqa: ANN401 - raw JSON value
    if isinstance(value, int):
        return PINO_LEVELS.get(value, str(value))
    if isinstance(value, str):
        return PINO_LEVELS.get(int(value), value) if value.isdigit() else value.lower()
    return ""


def _first_line(message: str) -> str:
    return next((ln.strip() for ln in message.splitlines() if ln.strip()), "")


def read_line(message: str) -> Fields:
    """Pull the headline, detail, level and correlation id out of one log line.

    @param message - The line's `message` field (a rejoined event for split services)
    @returns The fields; a line that is not structured is its own headline
    """
    m = _CORRELATION.search(message)
    correlation_id = m.group(1) if m else ""
    obj = _json(message) or _inspect(message)
    if obj is None:
        return Fields(headline=_first_line(message), correlation_id=correlation_id)
    ctx = obj.get("context")
    return Fields(
        headline=_text(obj, "message", "msg") or _first_line(message),
        detail=_text(ctx, "class", "error") or _text(obj, "error", "detail"),
        level=_level(obj.get("level")),
        correlation_id=correlation_id,
    )


def _signature(text: str) -> str:
    for pattern, mask in _MASKS:
        text = pattern.sub(mask, text)
    return text


def problems(view: LogView) -> list[Problem]:
    """Group the view's lines into problems, the most frequent first.

    @param view - The rendered lines
    @returns One Problem per (service, headline, detail), ids and numbers masked
    """
    groups: dict[tuple[str, str, str], Problem] = {}
    for lines in view.by_service.values():
        for ln in lines:
            f = read_line(ln.message)
            key = (ln.service, _signature(f.headline), _signature(f.detail))
            problem = groups.get(key)
            if problem is None:
                problem = groups[key] = Problem(ln.service, f.headline, f.detail)
            problem.lines.append(ln)
            if f.correlation_id and f.correlation_id not in problem.correlation_ids:
                problem.correlation_ids.append(f.correlation_id)
    return sorted(groups.values(), key=lambda p: (-len(p.lines), p.lines[0].timestamp))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _cut(text: str, width: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= width else flat[: width - 1] + "…"


def _every(seconds: int) -> str:
    return f"{seconds} s" if seconds < 120 else f"{round(seconds / 60)} min"


def _facts(p: Problem) -> str:
    facts = [_cut(p.detail, 80)] if p.detail and p.detail != p.headline else []
    first, last = p.lines[0].timestamp[11:19], p.lines[-1].timestamp[11:19]
    span = first if first == last else f"{first} → {last}"
    if (every := p.period()) is not None:
        span += f", every {_every(every)}"
    facts += [_plural(len(p.lines), "line"), span]
    if p.correlation_ids:
        facts.append(_plural(len(p.correlation_ids), "correlation id"))
    facts.append(_plural(len(p.pods), "pod"))
    return " · ".join(facts)


def format_problems(found: list[Problem]) -> str:
    """The numbered list of problems, two lines each.

    @param found - Problems from `problems()`
    @returns The text
    """
    if not found:
        return "No lines matched."
    width = max(len(p.service) for p in found)
    blocks = [
        f"{i:>2}. {p.service:<{width}}  {_cut(p.headline, 110)}\n"
        + " " * (width + 6)
        + _facts(p)
        for i, p in enumerate(found, 1)
    ]
    return "\n\n".join(blocks)


def _window(view: LogView) -> str:
    start, end = view.window
    if start[:10] == end[:10]:
        return f"{start[:10]} {start[11:19]} → {end[11:19]} UTC"
    return f"{start[:10]} {start[11:19]} → {end[:10]} {end[11:19]} UTC"


def format_digest(view: LogView, *, hint: str) -> str:
    """The default answer: what kinds of line matched, how often, where to look next.

    @param view - The rendered lines
    @param hint - How to see more on this surface (chat commands, a CLI flag, an MCP argument)
    @returns The text
    """
    found = problems(view)
    q = view.query
    header = [
        _plural(view.shown, f"{q.level} line" if q.level else "line"),
        q.env,
        _window(view),
        _plural(len(found), "kind"),
    ]
    if view.total > view.shown:
        order = "newest" if q.newest_first else "oldest"
        header.append(f"{order} {view.shown} of {view.total} matching lines")
    out = [" · ".join(header), "", format_problems(found), ""]
    if hint and found:
        out.append(hint)
    out.append(f"Dashboards: {view.link}")
    if view.snapshot:
        out.append(f"Snapshot: {view.snapshot}")
    return "\n".join(out)


def _short_pod(pod: str) -> str:
    return "-".join(pod.rsplit("-", 2)[-2:]) if pod else "?"


def _pretty(message: str) -> list[str]:
    obj = _json(message)
    if obj is None:
        return message.splitlines()
    stack = _text(obj, "stack")
    obj = {k: v for k, v in obj.items() if k != "stack"}
    ctx = obj.get("context")
    if isinstance(ctx, dict):
        stack = stack or _text(ctx, "stack")
        obj["context"] = {k: v for k, v in ctx.items() if k != "stack"}
    lines = json.dumps(obj, indent=2, ensure_ascii=False).splitlines()
    if stack:
        lines += ["stack:", *stack.splitlines()[:STACK_FRAMES]]
    return lines


def format_problem(problem: Problem, number: int) -> str:
    """One problem in full: its facts, its correlation ids and one example line.

    @param problem - The problem
    @param number - Its number in the digest
    @returns The text
    """
    out = [f"{number}. {problem.service} · {problem.headline}", f"   {_facts(problem)}"]
    ids = problem.correlation_ids
    if ids:
        more = f" +{len(ids) - SHOWN_IDS} more" if len(ids) > SHOWN_IDS else ""
        out.append(f"Correlation ids ({len(ids)}): {', '.join(ids[:SHOWN_IDS])}{more}")
    ex = problem.example()
    out.append(f"\nExample, the shortest line ({ex.timestamp}, pod {_short_pod(ex.pod)}):")
    body = _pretty(ex.message)
    out += body[:EXAMPLE_LINES]
    if len(body) > EXAMPLE_LINES:
        out.append(f"… {len(body) - EXAMPLE_LINES} more lines (/raw shows every line)")
    return "\n".join(out)
