"""Google Gemini adapters — generation and embeddings."""

import re
from collections.abc import AsyncIterator

import structlog
from google import genai
from google.genai import types

from investigator.core.config import EmbeddingSettings, LLMSettings
from investigator.core.embeddings import EmbeddingProvider, EmbeddingResult
from investigator.core.llm import LLMProvider, LLMResponse
from investigator.core.retry import RetryPolicy, with_retry

logger = structlog.get_logger(__name__)

# Transient on Gemini: 429 is the per-minute quota, 5xx is the service itself.
# 400 INVALID_ARGUMENT is a request the caller built wrong and will never pass.
_RETRYABLE_STATUS = (
    "429", "RESOURCE_EXHAUSTED", "500", "503", "UNAVAILABLE", "DEADLINE_EXCEEDED",
)


def _is_retryable(exc: Exception) -> bool:
    """True when a Gemini failure is worth another attempt."""
    code = getattr(exc, "code", None)
    if code in (429, 500, 502, 503, 504):
        return True
    if isinstance(exc, TimeoutError):
        return True
    return any(marker in str(exc) for marker in _RETRYABLE_STATUS)


def _retry_after(exc: Exception) -> float | None:
    """Read Gemini's own RetryInfo hint, in seconds, when it supplies one."""
    match = re.search(r"'retryDelay':\s*'(\d+(?:\.\d+)?)s'", str(exc))
    return float(match.group(1)) if match else None


def _visible_text(response: types.GenerateContentResponse) -> str:
    """Concatenate non-thought text parts of the first candidate.

    Reading parts directly rather than `.text` avoids the SDK's warning when a
    response mixes text with other part types.
    """
    candidates = response.candidates or []
    if not candidates:
        return ""
    content = candidates[0].content
    parts = (content.parts if content else None) or []
    return "".join(p.text for p in parts if not p.thought and p.text)


def _usage(response: types.GenerateContentResponse) -> tuple[int, int]:
    """Return (prompt_tokens, completion_tokens) from a response."""
    usage = response.usage_metadata
    if usage is None:
        return 0, 0
    return usage.prompt_token_count or 0, usage.candidates_token_count or 0


def _client(api_key: str, base_url: str, timeout_seconds: float) -> genai.Client:
    """Build a Gemini client, honouring an endpoint override."""
    http_options = types.HttpOptions(timeout=int(timeout_seconds * 1000))
    if base_url:
        http_options.base_url = base_url
    return genai.Client(api_key=api_key, http_options=http_options)


class GeminiLLM(LLMProvider):
    """Text generation backed by the Gemini API.

    @param settings - LLM configuration
    """

    name = "gemini"

    def __init__(self, settings: LLMSettings) -> None:
        self._model = settings.resolved_model()
        self._max_tokens = settings.max_tokens
        self._client = _client(
            settings.require_api_key(), settings.base_url, settings.timeout_seconds
        )

    def _config(self, system: str, temperature: float) -> types.GenerateContentConfig:
        """Build the per-call generation config."""
        return types.GenerateContentConfig(
            system_instruction=system or None,
            temperature=temperature,
            max_output_tokens=self._max_tokens,
        )

    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> LLMResponse:
        """Generate a completion via generateContent."""
        logger.debug("gemini_generate", model=self._model)
        response = await self._client.aio.models.generate_content(
            model=self._model,
            contents=prompt,
            config=self._config(system, temperature),
        )
        prompt_tokens, completion_tokens = _usage(response)
        return LLMResponse(
            text=_visible_text(response),
            model=response.model_version or self._model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def stream(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> AsyncIterator[str]:
        """Stream completion chunks via streamGenerateContent."""
        stream = await self._client.aio.models.generate_content_stream(
            model=self._model,
            contents=prompt,
            config=self._config(system, temperature),
        )
        async for chunk in stream:
            if text := _visible_text(chunk):
                yield text

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aio.aclose()


class GeminiEmbedding(EmbeddingProvider):
    """Embeddings backed by the Gemini API.

    @param settings - Embedding configuration
    """

    name = "gemini"

    def __init__(self, settings: EmbeddingSettings) -> None:
        self._model = settings.resolved_model()
        self._dimensions = settings.resolved_dimensions()
        self._client = _client(
            settings.require_api_key(), settings.base_url, settings.timeout_seconds
        )
        # The Gemini SDK does not retry on its own, unlike the OpenAI and
        # Anthropic clients which take max_retries directly. Quota here is per
        # minute, so the backoff has to be able to reach a full quota window --
        # a batch of 100 texts counts as 100 requests, and no batch size avoids
        # that. Free-tier keys generally need max_retries well above the
        # default 3; the failure names the quota when it runs out.
        self._retry = RetryPolicy(
            attempts=max(1, settings.max_retries + 1),
            base_delay=5.0,
            max_delay=90.0,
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

        response = await with_retry(
            lambda: self._client.aio.models.embed_content(
                model=self._model,
                contents=texts,  # type: ignore[arg-type]
                config=types.EmbedContentConfig(output_dimensionality=self._dimensions),
            ),
            is_retryable=_is_retryable,
            retry_after=_retry_after,
            policy=self._retry,
            describe=f"gemini embed_batch ({len(texts)} texts)",
        )
        vectors = [list(e.values or []) for e in (response.embeddings or [])]
        self._verify(vectors)
        return EmbeddingResult(
            vectors=vectors,
            model=self._model,
            dimensions=self._dimensions,
        )

    @property
    def max_batch_size(self) -> int:
        """Gemini rejects more than 100 texts per BatchEmbedContentsRequest.

        Exceeding it returns 400 INVALID_ARGUMENT and aborts the whole indexing
        run, so the ceiling is declared rather than discovered.
        """
        return 100

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aio.aclose()
