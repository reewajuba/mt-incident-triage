"""Anthropic adapter.

Generation only — Anthropic publishes no embeddings API, which is why the LLM
and embedding providers are configured independently.
"""

from collections.abc import AsyncIterator

import structlog
from anthropic import AsyncAnthropic

from investigator.core.config import LLMSettings
from investigator.core.llm import LLMProvider, LLMResponse

logger = structlog.get_logger(__name__)


class AnthropicLLM(LLMProvider):
    """Text generation backed by the Anthropic Messages API.

    @param settings - LLM configuration
    """

    name = "anthropic"

    def __init__(self, settings: LLMSettings) -> None:
        self._model = settings.resolved_model()
        self._max_tokens = settings.max_tokens
        self._client = AsyncAnthropic(
            api_key=settings.require_api_key(),
            base_url=settings.base_url or None,
            max_retries=settings.max_retries,
            timeout=settings.timeout_seconds,
        )

    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> LLMResponse:
        """Generate a completion via the Messages API."""
        logger.debug("anthropic_generate", model=self._model)
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=self._max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        return LLMResponse(
            text=text,
            model=response.model,
            prompt_tokens=response.usage.input_tokens,
            completion_tokens=response.usage.output_tokens,
        )

    async def stream(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> AsyncIterator[str]:
        """Stream completion text via the Messages API."""
        async with self._client.messages.stream(
            model=self._model,
            max_tokens=self._max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
        ) as stream:
            async for text in stream.text_stream:
                yield text

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.close()
