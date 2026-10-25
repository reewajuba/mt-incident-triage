"""Core infrastructure: config, logging, and provider abstractions.

Only interfaces are exported here. Concrete adapters live in
investigator.core.providers and are reached through build_llm / build_embedder,
never imported by name from outside that package.
"""

from investigator.core.config import ConfigurationError, Settings, get_settings
from investigator.core.embeddings import (
    EmbeddingDimensionError,
    EmbeddingProvider,
    EmbeddingResult,
)
from investigator.core.llm import LLMProvider, LLMResponse
from investigator.core.vectordb import (
    QdrantStore,
    SearchResult,
    VectorDimensionMismatchError,
    VectorDocument,
    VectorStore,
)

__all__ = [
    "ConfigurationError",
    "EmbeddingDimensionError",
    "EmbeddingProvider",
    "EmbeddingResult",
    "LLMProvider",
    "LLMResponse",
    "QdrantStore",
    "SearchResult",
    "Settings",
    "VectorDimensionMismatchError",
    "VectorDocument",
    "VectorStore",
    "get_settings",
]
