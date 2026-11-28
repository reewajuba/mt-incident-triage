"""Seam: one chat turn. Question (+ previous LogQuery) -> what to do next.

The LLM is faked at the provider boundary (its `generate`), so the real JSON
parsing and validation run. Real model quality is the job of evals/logquery.jsonl.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest

from triage.core.llm import LLMProvider, LLMResponse
from triage.logs import LogQuery, ServiceMap
from triage.logs.chat import (
    ChatError,
    ExplainTurn,
    ReplyTurn,
    SearchTurn,
    Turn,
    explain,
    plan_turn,
)
from triage.logs.digest import problems
from triage.logs.render import LogView, render

NOW = datetime(2026, 11, 25, 10, 0, 0, tzinfo=UTC)


class ScriptedLLM(LLMProvider):
    """Returns the scripted replies in order; records the prompts it saw."""

    name = "scripted"

    def __init__(self, *replies: dict[str, Any] | str) -> None:
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.prompts: list[str] = []

    async def generate(
        self,
        prompt: str,
        *,
        system: str = "",
        temperature: float = 0.7,
    ) -> LLMResponse:
        self.prompts.append(prompt)
        return LLMResponse(text=self.replies.pop(0), model="scripted")

    async def stream(  # pragma: no cover - not used
        self,
        prompt: str,
        *,
        system: str = "",
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        yield ""

    async def close(self) -> None:
        return None


async def _turn(llm: ScriptedLLM, question: str, previous: LogQuery | None = None) -> Turn:
    return await plan_turn(question, previous, llm, ServiceMap.load(), now=NOW)


async def test_a_question_becomes_a_validated_log_query() -> None:
    llm = ScriptedLLM(
        {
            "action": "search",
            "query": {
                "env": "preprod",
                "services": ["resolver"],
                "level": "error",
                "last_minutes": 60,
            },
        },
    )

    turn = await _turn(llm, "errors in the resolver in preprod in the last hour")

    assert isinstance(turn, SearchTurn)
    assert turn.query == LogQuery(
        env="preprod", services=["resolver"], level="error", last_minutes=60
    )


async def test_a_follow_up_refines_and_keeps_the_previous_fields() -> None:
    previous = LogQuery(services=["notification"], correlation_id="abc-123", last_minutes=30)
    llm = ScriptedLLM({"action": "refine", "query": {"level": "error"}})

    turn = await _turn(llm, "only errors", previous)

    assert isinstance(turn, SearchTurn)
    assert turn.query.services == ["notification"]
    assert turn.query.correlation_id == "abc-123"
    assert turn.query.last_minutes == 30
    assert turn.query.level == "error"


async def test_a_refine_can_clear_a_field_with_null() -> None:
    previous = LogQuery(services=["notification"], correlation_id="abc-123")
    llm = ScriptedLLM({"action": "refine", "query": {"correlation_id": None}})

    turn = await _turn(llm, "drop the correlation id", previous)

    assert isinstance(turn, SearchTurn)
    assert turn.query.correlation_id is None
    assert turn.query.services == ["notification"]


async def test_an_invalid_query_is_sent_back_once_for_repair() -> None:
    llm = ScriptedLLM(
        {"action": "search", "query": {"services": ["billing"]}},
        {"action": "search", "query": {"services": ["emailer"]}},
    )

    turn = await _turn(llm, "emailer logs")

    assert isinstance(turn, SearchTurn)
    assert turn.query.services == ["emailer"]
    assert "billing" in llm.prompts[1]


async def test_a_query_still_invalid_after_repair_is_a_chat_error() -> None:
    bad = {"action": "search", "query": {"limit": 9999}}
    llm = ScriptedLLM(bad, bad)

    with pytest.raises(ChatError, match="limit"):
        await _turn(llm, "everything")


async def test_explain_and_reply_are_not_searches() -> None:
    explain = await _turn(
        ScriptedLLM({"action": "explain"}), "why did it fail?", LogQuery(services=["emailer"])
    )
    reply = await _turn(ScriptedLLM({"action": "reply", "reply": "Which env?"}), "logs pls")

    assert isinstance(explain, ExplainTurn)
    assert isinstance(reply, ReplyTurn)
    assert reply.text == "Which env?"


def _view() -> LogView:
    def hit(ts: str, deployment: str, message: str) -> dict[str, Any]:
        return {
            "_source": {
                "@timestamp": ts,
                "message": message,
                "kubernetes": {"deployment": {"name": deployment}, "pod": {"name": "p-1-a"}},
            },
        }

    template = '{"message":"Template missing","level":"error"}'
    auth = '{"message":"Auth failed","level":"error"}'
    hits = [
        hit("2026-11-25T09:58:00Z", "cc-121-emailer", template),
        hit("2026-11-25T09:59:00Z", "cc-121-emailer", template),
        hit("2026-11-25T09:59:30Z", "cc-125-mtconnect-api", auth),
    ]
    response = {"hits": {"total": {"value": 3}, "hits": hits}}
    return render(LogQuery(level="error"), response, ServiceMap.load(), now=NOW)


async def test_explain_sends_the_digest_with_one_example_per_problem() -> None:
    llm = ScriptedLLM("Two problems.")

    await explain("what is wrong?", _view(), llm)

    assert "1. emailer" in llm.prompts[0]
    assert "2. mtconnect-api" in llm.prompts[0]
    assert llm.prompts[0].count('"message":"Template missing"') == 1


async def test_explain_of_one_problem_sends_only_its_lines() -> None:
    llm = ScriptedLLM("The template is missing.")
    view = _view()

    await explain("explain 1", view, llm, problem=problems(view)[0])

    assert llm.prompts[0].count('"message":"Template missing"') == 2
    assert "Auth failed" not in llm.prompts[0]
