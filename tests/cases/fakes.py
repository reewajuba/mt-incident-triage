"""Test doubles at the run's edges: the log cluster and the model."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from triage.core.llm import LLMProvider, LLMResponse
from triage.logs.compile import CompiledQuery


def emailer_line(
    doc: str, timestamp: str, message: str, correlation_id: str, trace: str,
) -> dict[str, Any]:
    """One emailer hit as pre-prod OpenSearch returns it (mt-logger-v3 JSON)."""
    logged = json.dumps(
        {
            "context": {"ctx": {"correlationId": correlation_id}, "serviceName": "mtf-emailer"},
            "level": "info",
            "message": message,
            "trace_id": trace,
        },
    )
    return {
        "_index": "telegraf-2026.11.29",
        "_id": doc,
        "_source": {
            "@timestamp": timestamp,
            "message": logged,
            "kubernetes": {"deployment": {"name": "cc-121-emailer"}, "pod": {"name": "emailer-0"}},
        },
    }


class FakeCluster:
    """Answers every search that selects the emailer with the given hits; counts searches."""

    def __init__(self, hits: list[dict[str, Any]]) -> None:
        self.hits = hits
        self.searches = 0

    def search(self, compiled: CompiledQuery) -> dict[str, Any]:
        self.searches += 1
        hits = self.hits if "cc-121-emailer" in json.dumps(compiled.body) else []
        return {"hits": {"total": {"value": len(hits)}, "hits": hits}}


class FakeModel(LLMProvider):
    """Replies with the given JSON objects in turn; records each prompt."""

    name = "fake"

    def __init__(self, *replies: dict[str, Any]) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7,
    ) -> LLMResponse:
        self.prompts.append(prompt)
        return LLMResponse(
            text=json.dumps(self.replies.pop(0)), model="fake", prompt_tokens=100,
            completion_tokens=20,
        )

    async def stream(
        self, prompt: str, *, system: str = "", temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        raise NotImplementedError
        yield ""

    async def close(self) -> None:
        return None
