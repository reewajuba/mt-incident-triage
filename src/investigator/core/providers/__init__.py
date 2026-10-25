"""Provider construction — the single place adapters are instantiated.

Callers ask for an interface and get whatever the configuration selected. No
module outside this package may name a provider; if grep for "openai" or
"ollama" hits a skill, a pipeline or a CLI command, the abstraction has leaked.

SDK imports are deferred so an unused provider's dependency need not be
installed — and a missing one reports the package to install rather than a bare
ModuleNotFoundError.
"""

from collections.abc import Callable

from investigator.core.config import PROVIDER_EXTRAS, ConfigurationError, Settings
from investigator.core.embeddings import EmbeddingProvider
from investigator.core.llm import LLMProvider
from investigator.core.vectordb import QdrantStore, VectorStore

__all__ = [
    "ConfigurationError",
    "build_embedder",
    "build_llm",
    "build_vector_store",
]

def _load[T](provider: str, build: Callable[[], T]) -> T:
    """Run a deferred provider import, turning a missing SDK into a fixable message.

    @param provider - Provider name, used to name the remedy
    @param build - Thunk that imports the adapter and constructs it
    @returns The constructed adapter
    @raises ConfigurationError - The provider's package is not installed
    """
    try:
        return build()
    except ImportError as exc:
        extra = PROVIDER_EXTRAS.get(provider, provider)
        raise ConfigurationError(
            f"Provider '{provider}' needs a package that is not installed ({exc}). "
            f'Install it with:  pip install -e ".[{extra}]"  '
            f"(or 'make install-all' for every provider)."
        ) from exc


def _openai_llm(settings: Settings) -> LLMProvider:
    from investigator.core.providers.openai_provider import OpenAICompatibleLLM

    return OpenAICompatibleLLM(settings.llm)


def _anthropic_llm(settings: Settings) -> LLMProvider:
    from investigator.core.providers.anthropic_provider import AnthropicLLM

    return AnthropicLLM(settings.llm)


def _gemini_llm(settings: Settings) -> LLMProvider:
    from investigator.core.providers.gemini_provider import GeminiLLM

    return GeminiLLM(settings.llm)


def _ollama_llm(settings: Settings) -> LLMProvider:
    from investigator.core.providers.ollama_provider import OllamaLLM

    return OllamaLLM(settings.llm, settings.ollama)


def _openai_embedding(settings: Settings) -> EmbeddingProvider:
    from investigator.core.providers.openai_provider import OpenAIEmbedding

    return OpenAIEmbedding(settings.embedding)


def _gemini_embedding(settings: Settings) -> EmbeddingProvider:
    from investigator.core.providers.gemini_provider import GeminiEmbedding

    return GeminiEmbedding(settings.embedding)


def _ollama_embedding(settings: Settings) -> EmbeddingProvider:
    from investigator.core.providers.ollama_provider import OllamaEmbedding

    return OllamaEmbedding(settings.embedding, settings.ollama)


_LLM_BUILDERS: dict[str, Callable[[Settings], LLMProvider]] = {
    "openai": _openai_llm,
    "anthropic": _anthropic_llm,
    "gemini": _gemini_llm,
    "ollama": _ollama_llm,
}

_EMBEDDING_BUILDERS: dict[str, Callable[[Settings], EmbeddingProvider]] = {
    "openai": _openai_embedding,
    "gemini": _gemini_embedding,
    "ollama": _ollama_embedding,
}


def build_llm(settings: Settings) -> LLMProvider:
    """Construct the configured text-generation provider.

    @param settings - Application settings
    @returns An LLMProvider implementation
    @raises ConfigurationError - Unsupported provider, or its SDK is missing
    """
    provider = settings.llm.provider
    builder = _LLM_BUILDERS.get(provider)
    if builder is None:
        supported = ", ".join(sorted(_LLM_BUILDERS))
        raise ConfigurationError(
            f"Unsupported LLM provider: {provider!r}. Supported: {supported}."
        )
    return _load(provider, lambda: builder(settings))


def build_embedder(settings: Settings) -> EmbeddingProvider:
    """Construct the configured embedding provider.

    @param settings - Application settings
    @returns An EmbeddingProvider implementation
    @raises ConfigurationError - Unsupported provider, or its SDK is missing
    """
    provider = settings.embedding.provider
    builder = _EMBEDDING_BUILDERS.get(provider)
    if builder is None:
        supported = ", ".join(sorted(_EMBEDDING_BUILDERS))
        raise ConfigurationError(
            f"Unsupported embedding provider: {provider!r}. Supported: {supported}."
        )
    return _load(provider, lambda: builder(settings))


def build_vector_store(settings: Settings) -> VectorStore:
    """Construct the vector store, namespaced to the active embedding model.

    Vectors from different models share no space, so each model addresses its
    own collections rather than colliding with whatever is already stored.

    @param settings - Application settings
    @returns A VectorStore implementation
    """
    return QdrantStore(settings.qdrant, namespace=settings.embedding.collection_namespace())
