"""Eval: question -> LogQuery through the configured LLM (phase 1 done-criterion).

Each case in logquery.jsonl runs one real `plan_turn`. A case passes when every
field it names matches and the model added no filter it did not ask for: one
invented filter returns zero lines, which reads as "no logs".

Real model calls. Run with `make eval` (needs the LLM in .env, e.g. OmniRoute);
skipped otherwise. Raw model answers go to ~/.triage/evals/ for comparing runs.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from triage.core.llm import LLMProvider, LLMResponse
from triage.logs import LogQuery, ServiceMap
from triage.logs.chat import ChatError, ExplainTurn, ReplyTurn, SearchTurn, Turn, plan_turn

if os.environ.get("TRIAGE_EVAL") != "1":
    pytest.skip("real LLM calls: run with `make eval`", allow_module_level=True)

CASES_FILE = Path(__file__).with_name("logquery.jsonl")
RESULTS_DIR = Path.home() / ".triage" / "evals"
# Fixed so "last hour", "today" and "yesterday" always mean the same window.
NOW = datetime(2026, 11, 27, 18, 0, 0, tzinfo=UTC)
FILTERS = ("level", "correlation_id", "user_id", "org_id", "operation", "text")
CLOCK_SLACK = timedelta(minutes=1)

CASES = [json.loads(line) for line in CASES_FILE.read_text().splitlines() if line.strip()]
RECORDS: list[dict[str, Any]] = []


class Recording(LLMProvider):
    """Passes calls to the real provider and keeps each structured answer."""

    def __init__(self, inner: LLMProvider) -> None:
        self.inner = inner
        self.name = inner.name
        self.answers: list[dict[str, Any]] = []

    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> LLMResponse:
        return await self.inner.generate(prompt, system=system, temperature=temperature)

    def stream(  # pragma: no cover - not used
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> AsyncIterator[str]:
        return self.inner.stream(prompt, system=system, temperature=temperature)

    async def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str = "",
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        answer = await self.inner.generate_json(
            prompt, schema=schema, system=system, temperature=temperature
        )
        self.answers.append(answer)
        return answer

    async def close(self) -> None:
        await self.inner.close()


def _action(turn: Turn) -> str:
    if isinstance(turn, SearchTurn):
        return "search"
    if isinstance(turn, ExplainTurn):
        return "explain"
    assert isinstance(turn, ReplyTurn)
    return "reply"


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _close(got: datetime | None, want: str) -> bool:
    return got is not None and abs(got.astimezone(UTC) - _utc(want)) <= CLOCK_SLACK


def _window_misses(q: LogQuery, expect: dict[str, Any]) -> list[str]:
    if "start" in expect:
        misses = [] if _close(q.start, expect["start"]) else [f"start: got {q.start}"]
        if "end" in expect and not _close(q.end, expect["end"]):
            misses.append(f"end: got {q.end}")
        return misses
    want = expect.get("last_minutes", 15)
    if q.start is not None or q.end is not None:
        return [f"window: want last {want} min, got {q.start} -> {q.end}"]
    return [] if q.last_minutes == want else [f"last_minutes: want {want}, got {q.last_minutes}"]


def _text_ok(got: str | None, want: str | dict[str, list[str]]) -> bool:
    accepted = want["any_of"] if isinstance(want, dict) else [want]
    return got is not None and got.strip().lower() in {a.lower() for a in accepted}


def score(case: dict[str, Any], turn: Turn, smap: ServiceMap) -> list[str]:
    """Return what the model got wrong; empty means the case passes.

    A case names one answer (`expect`, `free`) or several acceptable ones
    (`any_of`, a list of {expect, free}); then the closest answer's misses count.

    @param case - One line of logquery.jsonl
    @param turn - What plan_turn decided
    @param smap - The service map, to resolve aliases
    @returns One message per wrong field
    """
    want_action, got_action = case.get("action", "search"), _action(turn)
    if want_action != got_action:
        return [f"action: want {want_action}, got {got_action}"]
    if not isinstance(turn, SearchTurn):
        return []
    answers = case.get("any_of", [case])
    misses = [
        _misses(turn.query, a.get("expect", {}), set(a.get("free", [])), smap) for a in answers
    ]
    return min(misses, key=len)


def _misses(q: LogQuery, expect: dict[str, Any], free: set[str], smap: ServiceMap) -> list[str]:
    misses: list[str] = []
    if q.env != expect.get("env", "preprod"):
        misses.append(f"env: want {expect.get('env', 'preprod')}, got {q.env}")
    services = {smap.resolve(s) for s in q.services}
    if services != set(expect.get("services", [])):
        misses.append(f"services: want {expect.get('services', [])}, got {sorted(services)}")
    if "window" not in free:
        misses += _window_misses(q, expect)
    for name in FILTERS:
        if name in free:
            continue
        got, want = getattr(q, name), expect.get(name)
        ok = _text_ok(got, want) if name == "text" and want is not None else got == want
        if not ok:
            misses.append(f"{name}: want {want!r}, got {got!r}")
    for name in ("limit", "newest_first"):
        if name in expect and name not in free and getattr(q, name) != expect[name]:
            misses.append(f"{name}: want {expect[name]!r}, got {getattr(q, name)!r}")
    return misses


@pytest.fixture(scope="session", autouse=True)
def _save_records() -> Iterator[None]:
    yield
    if not RECORDS:
        return
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    stamp = f"{now.strftime('%Y%m%dT%H%M%S')}{now.microsecond // 1000:03d}Z"
    path = RESULTS_DIR / f"logquery-{stamp}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in RECORDS), encoding="utf-8")
    passed = sum(not r["misses"] for r in RECORDS)
    print(f"\nlogquery eval: {passed}/{len(RECORDS)} passed · answers in {path}")


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
async def test_question_becomes_the_right_log_query(case: dict[str, Any]) -> None:
    from triage.core.config import Settings
    from triage.core.providers import build_llm

    smap = ServiceMap.load()
    previous = LogQuery.model_validate(case["previous"]) if "previous" in case else None
    settings = Settings.load()
    llm = Recording(build_llm(settings))
    turn: Turn | None = None
    async with llm:
        try:
            turn = await plan_turn(case["question"], previous, llm, smap, now=NOW)
        except ChatError as exc:
            misses = [str(exc)]

    if turn is not None:
        misses = score(case, turn, smap)
    RECORDS.append(
        {
            "id": case["id"],
            "model": f"{settings.llm.provider}/{settings.llm.resolved_model()}",
            "answers": llm.answers,
            "query": turn.query.model_dump(mode="json") if isinstance(turn, SearchTurn) else None,
            "misses": misses,
        },
    )
    assert not misses, "; ".join(misses)
