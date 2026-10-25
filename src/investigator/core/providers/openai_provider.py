"""OpenAI-compatible adapters.

One wire format, many vendors: with `base_url` set these also drive Azure
OpenAI, OpenRouter, Together, Groq, Fireworks, vLLM and LM Studio.
"""

from collections.abc import AsyncIterator
from typing import Any

import structlog
from openai import AsyncOpenAI

from investigator.core.config import EmbeddingSettings, LLMSettings
from investigator.core.embeddings import EmbeddingProvider, EmbeddingResult
from investigator.core.llm import LLMProvider, LLMResponse

logger = structlog.get_logger(__name__)

# Only the -3 family accepts a server-side `dimensions` override.
_SHORTENABLE_PREFIX = "text-embedding-3"


def _messages(prompt: str, system: str) -> list[dict[str, str]]:
    """Build a chat message list, omitting an empty system turn."""
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    return messages


class OpenAICompatibleLLM(LLMProvider):
    """Text generation over the OpenAI chat-completions wire format.

    @param settings - LLM configuration
    """

    enforces_json = True

    def __init__(self, settings: LLMSettings) -> None:
        self.name = settings.provider
        self._model = settings.resolved_model()
        self._max_tokens = settings.max_tokens
        self._client = AsyncOpenAI(
            api_key=settings.require_api_key() or "not-needed",
            base_url=settings.base_url or None,
            max_retries=settings.max_retries,
            timeout=settings.timeout_seconds,
        )

    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> LLMResponse:
        """Generate a completion via /chat/completions."""
        logger.debug("openai_generate", model=self._model)
        response = await self._client.chat.completions.create(
            model=self._model,
            messages=_messages(prompt, system),  # type: ignore[arg-type]
            temperature=temperature,
            max_tokens=self._max_tokens,
        )
        choice = response.choices[0]
        usage = response.usage
        return LLMResponse(
            text=choice.message.content or "",
            model=response.model,
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
        )

    async def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str = "",
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        """Generate JSON with the endpoint enforcing that it *is* JSON.

        `json_object` mode is used rather than `json_schema`: the schema itself
        still goes in the prompt, but only the weaker constraint is portable.
        This adapter drives any OpenAI-compatible endpoint, and schema
        enforcement is unevenly implemented across them — asking for it and
        having the request rejected would be worse than not asking.

        Falls back to the interface default when the endpoint refuses the
        parameter at all, so an endpoint that supports neither still works.
        """
        from investigator.core.llm import _parse_json_object, _schema_instruction

        instruction = _schema_instruction(schema)
        combined = f"{system}\n\n{instruction}".strip() if system else instruction

        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=_messages(prompt, combined),  # type: ignore[arg-type]
                temperature=temperature,
                max_tokens=self._max_tokens,
                response_format={"type": "json_object"},
            )
        except Exception as exc:  # noqa: BLE001 — endpoint may not support it
            logger.debug("json_mode_unsupported", model=self._model, error=str(exc))
            return await super().generate_json(
                prompt, schema=schema, system=system, temperature=temperature
            )

        from investigator.core.llm import _reject_empty

        content = response.choices[0].message.content or ""
        usage = response.usage
        _reject_empty(
            LLMResponse(
                text=content,
                model=response.model,
                completion_tokens=usage.completion_tokens if usage else 0,
            ),
            self.name,
        )
        try:
            return _parse_json_object(content)
        except ValueError as exc:
            # json_object mode constrains the shape but does not guarantee it:
            # a reply cut off at max_tokens is still invalid JSON. Hand back to
            # the interface default, which retries with the parse error quoted
            # and raises StructuredOutputError if that fails too. Letting the
            # ValueError escape here skipped the retry and surfaced a traceback.
            logger.warning("json_mode_unparsed", model=self._model, error=str(exc))
            return await super().generate_json(
                prompt, schema=schema, system=system, temperature=temperature
            )

    async def stream(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> AsyncIterator[str]:
        """Stream completion chunks via /chat/completions."""
        stream = await self._client.chat.completions.create(
            model=self._model,
            messages=_messages(prompt, system),  # type: ignore[arg-type]
            temperature=temperature,
            max_tokens=self._max_tokens,
            stream=True,
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            if delta := chunk.choices[0].delta.content:
                yield delta

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.close()


class OpenAIEmbedding(EmbeddingProvider):
    """Embeddings over the OpenAI /embeddings wire format.

    @param settings - Embedding configuration
    """

    def __init__(self, settings: EmbeddingSettings) -> None:
        self.name = settings.provider
        self._model = settings.resolved_model()
        self._dimensions = settings.resolved_dimensions()
        self._client = AsyncOpenAI(
            api_key=settings.require_api_key() or "not-needed",
            base_url=settings.base_url or None,
            max_retries=settings.max_retries,
            timeout=settings.timeout_seconds,
        )

    @property
    def dimensions(self) -> int:
        """Return the pinned vector width."""
        return self._dimensions

    @property
    def model(self) -> str:
        """Return the embedding model identifier."""
        return self._model

    async def embed_text(self, text: str) -> list[float]:
        """Embed one string."""
        result = await self.embed_batch([text])
        return result.vectors[0] if result.vectors else []

    async def embed_batch(self, texts: list[str]) -> EmbeddingResult:
        """Embed a batch of strings in one request."""
        if not texts:
            return EmbeddingResult(vectors=[], model=self._model, dimensions=self._dimensions)

        extra = {}
        if self._model.startswith(_SHORTENABLE_PREFIX):
            extra["dimensions"] = self._dimensions

        response = await self._client.embeddings.create(
            model=self._model,
            input=texts,
            **extra,
        )
        # The API preserves input order, but sort by index to be explicit.
        ordered = sorted(response.data, key=lambda d: d.index)
        vectors = [list(d.embedding) for d in ordered]
        self._verify(vectors)
        return EmbeddingResult(
            vectors=vectors,
            model=response.model,
            dimensions=self._dimensions,
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.close()
