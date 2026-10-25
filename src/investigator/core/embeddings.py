"""Embedding provider abstraction.

Concrete adapters live in investigator.core.providers and are constructed through
investigator.core.providers.build_embedder — never directly by callers.

`dimensions` is a pinned configuration value, not something discovered from the
first API response: vector collections are created from it before any text has
been embedded.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class EmbeddingDimensionError(RuntimeError):
    """Raised when a provider returns vectors of an unexpected width."""


@dataclass
class EmbeddingResult:
    """Result of an embedding operation."""

    vectors: list[list[float]]
    model: str
    dimensions: int


class EmbeddingProvider(ABC):
    """Abstract interface for text embedding generation."""

    #: Provider identifier, e.g. "openai". Set by each adapter.
    name: str = "unknown"

    @abstractmethod
    async def embed_text(self, text: str) -> list[float]:
        """Embed a single text string.

        @param text - The text to embed
        @returns Dense vector representation
        """

    @abstractmethod
    async def embed_batch(self, texts: list[str]) -> EmbeddingResult:
        """Embed multiple texts in a single batch.

        @param texts - List of texts to embed
        @returns EmbeddingResult with all vectors
        """

    @abstractmethod
    async def close(self) -> None:
        """Release any held resources."""

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Return the pinned dimensionality of the embedding vectors."""

    @property
    @abstractmethod
    def model(self) -> str:
        """Return the model identifier used for embedding."""

    @property
    def max_batch_size(self) -> int:
        """Largest number of texts this provider accepts in one embed_batch call.

        Callers clamp their own batching to this. Adapters whose API documents a
        hard ceiling override it; the default is high enough not to constrain
        providers that publish none. Keeping the number here rather than in the
        caller is what stops the indexer from having to know provider names.
        """
        return 2048

    def _verify(self, vectors: list[list[float]]) -> None:
        """Fail fast when a provider disagrees with the pinned dimensionality.

        @param vectors - Vectors just returned by the provider
        @raises EmbeddingDimensionError - Any vector has an unexpected width
        """
        for vector in vectors:
            if len(vector) != self.dimensions:
                raise EmbeddingDimensionError(
                    f"{self.name}/{self.model} returned a {len(vector)}-dimension vector "
                    f"but configuration pins {self.dimensions}. Fix embedding.dimensions "
                    f"or embedding.model — do not write these vectors to the store."
                )

    async def __aenter__(self) -> "EmbeddingProvider":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()
