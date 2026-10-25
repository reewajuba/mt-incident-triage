"""Core infrastructure: config, logging, and provider abstractions.

Only interfaces are exported here. Concrete adapters live in
triage.core.providers and are reached through build_llm / build_embedder,
never imported by name from outside that package.
"""

from triage.core.config import ConfigurationError, Settings, get_settings
from triage.core.embeddings import (
    EmbeddingDimensionError,
    EmbeddingProvider,
    EmbeddingResult,
)
from triage.core.llm import LLMProvider, LLMResponse
from triage.core.vectordb import (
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
