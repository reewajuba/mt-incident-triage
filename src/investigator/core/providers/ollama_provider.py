"""Ollama adapters — a local runtime, now one provider option among several."""

import json
from collections.abc import AsyncIterator

import httpx
import structlog

from investigator.core.config import EmbeddingSettings, LLMSettings, OllamaSettings
from investigator.core.embeddings import EmbeddingProvider, EmbeddingResult
from investigator.core.llm import LLMProvider, LLMResponse

logger = structlog.get_logger(__name__)


class OllamaLLM(LLMProvider):
    """Text generation backed by a local Ollama instance.

    @param settings - LLM configuration
    @param ollama - Ollama connection settings (supplies the default endpoint)
    """

    name = "ollama"

    def __init__(self, settings: LLMSettings, ollama: OllamaSettings) -> None:
        self._model = settings.resolved_model()
        base_url = settings.base_url or ollama.base_url
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=settings.timeout_seconds,
        )

    def _payload(self, prompt: str, system: str, temperature: float, stream: bool) -> dict:
        """Build the /api/generate request body."""
        payload: dict = {
            "model": self._model,
            "prompt": prompt,
            "stream": stream,
            "options": {"temperature": temperature},
        }
        if system:
            payload["system"] = system
        return payload

    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> LLMResponse:
        """Generate text using Ollama's /api/generate endpoint."""
        logger.debug("ollama_generate", model=self._model)
        response = await self._client.post(
            "/api/generate", json=self._payload(prompt, system, temperature, stream=False)
        )
        response.raise_for_status()
        data = response.json()
        return LLMResponse(
            text=data.get("response", ""),
            model=data.get("model", self._model),
            prompt_tokens=data.get("prompt_eval_count", 0),
            completion_tokens=data.get("eval_count", 0),
        )

    async def stream(
        self, prompt: str, *, system: str = "", temperature: float = 0.7
    ) -> AsyncIterator[str]:
        """Stream tokens from Ollama's /api/generate endpoint."""
        async with self._client.stream(
            "POST", "/api/generate", json=self._payload(prompt, system, temperature, stream=True)
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                if text := chunk.get("response"):
                    yield text

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()


class OllamaEmbedding(EmbeddingProvider):
    """Embeddings backed by a local Ollama instance.

    @param settings - Embedding configuration
    @param ollama - Ollama connection settings (supplies the default endpoint)
    """

    name = "ollama"

    def __init__(self, settings: EmbeddingSettings, ollama: OllamaSettings) -> None:
        self._model = settings.resolved_model()
        self._dimensions = settings.resolved_dimensions()
        base_url = settings.base_url or ollama.base_url
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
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
        """Embed a batch of strings via /api/embed."""
        if not texts:
            return EmbeddingResult(vectors=[], model=self._model, dimensions=self._dimensions)

        response = await self._client.post(
            "/api/embed", json={"model": self._model, "input": texts}
        )
        response.raise_for_status()
        data = response.json()
        vectors = [list(v) for v in data.get("embeddings", [])]
        self._verify(vectors)
        return EmbeddingResult(
            vectors=vectors,
            model=data.get("model", self._model),
            dimensions=self._dimensions,
        )

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
