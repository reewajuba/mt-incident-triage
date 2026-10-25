"""LLM provider abstraction.

Concrete adapters live in investigator.core.providers and are constructed through
investigator.core.providers.build_llm — never directly by callers.
"""

import json
import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


class StructuredOutputError(RuntimeError):
    """Raised when a provider could not be made to return the requested shape."""


@dataclass
class LLMResponse:
    """Response from an LLM generation call."""

    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMProvider(ABC):
    """Abstract interface for LLM text generation."""

    #: Provider identifier, e.g. "openai". Set by each adapter.
    name: str = "unknown"

    @abstractmethod
    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> LLMResponse:
        """Generate a text completion.

        @param prompt - The user prompt
        @param system - Optional system prompt
        @param temperature - Sampling temperature (0.0 = deterministic)
        @returns LLMResponse with generated text and metadata
        """

    @abstractmethod
    def stream(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> AsyncIterator[str]:
        """Stream a text completion chunk-by-chunk.

        @param prompt - The user prompt
        @param system - Optional system prompt
        @param temperature - Sampling temperature
        @returns Async iterator of text chunks
        """

    #: Whether this adapter constrains output natively rather than by asking.
    #: Adapters that override generate_json with a native mechanism set True.
    enforces_json: bool = False

    async def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str = "",
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        """Generate a response conforming to a JSON schema.

        This default works on any provider: it states the schema, then parses
        what comes back, retrying once with the parse error quoted. Adapters
        whose API can constrain the output natively override it and set
        `enforces_json`.

        Asking is weaker than enforcing, which is why the retry exists — but a
        parsed-and-validated object is still categorically better than the
        string-munging it replaces, and it is the same object either way.

        @param prompt - The user prompt
        @param schema - JSON Schema the reply must satisfy
        @param system - Optional system prompt, extended with the schema
        @param temperature - Sampling temperature; structure wants determinism
        @returns The parsed object
        @raises StructuredOutputError - Output could not be parsed after a retry
        """
        instruction = _schema_instruction(schema)
        combined = f"{system}\n\n{instruction}".strip() if system else instruction

        response = await self.generate(prompt, system=combined, temperature=temperature)
        _reject_empty(response, self.name)
        try:
            return _parse_json_object(response.text)
        except ValueError as first:
            # Bind the message: Python clears the `as` name at block exit.
            reason = str(first)
        logger.warning("structured_output_unparsed", provider=self.name, error=reason)

        repair = (
            f"{prompt}\n\n"
            f"Your previous reply could not be parsed as JSON ({reason}). "
            "Reply with the JSON object only — no prose, no code fence."
        )
        retry = await self.generate(repair, system=combined, temperature=0.0)
        _reject_empty(retry, self.name)
        try:
            return _parse_json_object(retry.text)
        except ValueError as second:
            raise StructuredOutputError(
                f"{self.name} did not return parseable JSON after a retry ({second}). "
                f"Last reply began: {retry.text[:120]!r}"
            ) from second

    @abstractmethod
    async def close(self) -> None:
        """Release any held resources."""

    async def __aenter__(self) -> "LLMProvider":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()


def _reject_empty(response: LLMResponse, provider: str) -> None:
    """Fail clearly when a model returned nothing, rather than blaming the parser.

    A reasoning model spends `max_tokens` on thinking *and* output — the two
    share one budget on OpenAI-compatible endpoints. Exhaust it while still
    reasoning and the reply comes back empty with `completion_tokens` sitting
    exactly on the cap. Parsing that produces "no JSON object found", which
    sends you looking at the prompt instead of the ceiling.

    @param response - What the provider returned
    @param provider - Provider name, for the message
    @raises StructuredOutputError - The reply was empty
    """
    if response.text.strip():
        return

    raise StructuredOutputError(
        f"{provider}/{response.model} returned an empty reply after "
        f"{response.completion_tokens} completion tokens. Reasoning models spend "
        f"this budget on thinking as well as output, so a complex request can "
        f"exhaust it before producing anything. Raise llm.max_tokens, or choose "
        f"a model that does not reason."
    )


def _schema_instruction(schema: dict[str, Any]) -> str:
    """The system-prompt clause that asks for a shape."""
    return (
        "Reply with a single JSON object and nothing else. No prose before or "
        "after it, and no code fence. It must satisfy this JSON Schema:\n\n"
        f"{json.dumps(schema, indent=2)}"
    )


_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.S)


def _parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object out of a model reply.

    Models wrap JSON in fences and pad it with apologies however firmly they are
    told not to, so the object is extracted rather than assumed to be the whole
    reply.

    @param text - The raw reply
    @returns The parsed object
    @raises ValueError - Nothing parseable was found, or it was not an object
    """
    candidates = [match.group(1) for match in _FENCE.finditer(text)]
    candidates.append(text.strip())

    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for candidate in candidates:
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
        raise ValueError(f"expected a JSON object, got {type(parsed).__name__}")

    raise ValueError("no JSON object found in the reply")
