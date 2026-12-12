"""Application configuration via pydantic-settings.

Precedence: init kwargs > env vars > ~/.triage/config.yaml > defaults.

Model inference is a configured provider, not a hardcoded runtime. The LLM and
the embedding provider are configured *independently* because their change
costs differ: swapping the LLM affects only the next call, while swapping the
embedding model invalidates every vector already written to the store.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

TRIAGE_DIR = Path.home() / ".triage"
CONFIG_FILE = TRIAGE_DIR / "config.yaml"
_REPO_ENV = Path(__file__).resolve().parents[3] / ".env"

LLMProviderName = Literal["openai", "anthropic", "gemini", "ollama"]
EmbeddingProviderName = Literal["openai", "gemini", "ollama"]


class ConfigurationError(RuntimeError):
    """Raised when settings are internally inconsistent or incomplete."""


# Embedding dimensionality is a storage-format decision: it is baked into every
# vector collection. Declared statically so a collection is never created from a
# value discovered at runtime (which silently defaulted to 768 before).
KNOWN_EMBEDDING_DIMENSIONS: dict[str, int] = {
    # OpenAI
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
    # Gemini
    "gemini-embedding-001": 3072,
    "text-embedding-004": 768,
    # Ollama
    "nomic-embed-text": 768,
    "mxbai-embed-large": 1024,
    "all-minilm": 384,
    "snowflake-arctic-embed": 1024,
}

# A model name is provider-specific, so the default has to be too: selecting
# "gemini" and inheriting an OpenAI model name fails only at the first API call.
DEFAULT_LLM_MODELS: dict[str, str] = {
    "openai": "gpt-4o",
    "anthropic": "claude-sonnet-4-20250514",
    "gemini": "gemini-3.8-flash",
    "ollama": "qwen2.5-coder:7b",
}

DEFAULT_EMBEDDING_MODELS: dict[str, str] = {
    "openai": "text-embedding-3-small",
    "gemini": "gemini-embedding-001",
    "ollama": "nomic-embed-text",
}

# Optional-dependency group that supplies each provider's SDK.
PROVIDER_EXTRAS: dict[str, str] = {
    "openai": "ai",
    "anthropic": "anthropic",
    "gemini": "gemini",
    "ollama": "ollama",
}

# Conventional environment variables, consulted when no key is set explicitly.
_PROVIDER_KEY_ENV: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "ollama": (),
}


def _resolve_key(provider: str, configured: SecretStr) -> str:
    """Return the API key for a provider, falling back to conventional env vars.

    @param provider - Provider name
    @param configured - Explicitly configured key (may be empty)
    @returns The resolved key, or "" when the provider needs none
    """
    explicit = configured.get_secret_value()
    if explicit:
        return explicit
    for env_name in _PROVIDER_KEY_ENV.get(provider, ()):
        if value := os.environ.get(env_name):
            return value
    return ""


def _slug(text: str) -> str:
    """Normalise a model name into a collection-name-safe token."""
    return "".join(c if c.isalnum() else "_" for c in text).strip("_").lower()


class LLMSettings(BaseModel):
    """Text-generation provider settings.

    @param provider - Which adapter to construct
    @param model - Provider-specific model identifier
    @param base_url - Override endpoint; with provider "openai" this targets any
        OpenAI-compatible server (Azure, OpenRouter, Groq, vLLM, LM Studio)
    """

    provider: LLMProviderName = "openai"
    model: str = ""
    base_url: str = ""
    api_key: SecretStr = SecretStr("")
    # Output ceiling — and on OpenAI-compatible endpoints a reasoning model
    # spends it on thinking as well as output, from one shared budget. Measured
    # against deepseek-v4-flash on a review prompt: 8192 and 16384 both
    # returned an empty reply having burned the whole allowance reasoning;
    # 32768 answered using 6541 of it. It is a ceiling, not a target, so a
    # model that does not reason simply stops when it is done.
    max_tokens: int = 32768
    temperature: float = 0.7
    timeout_seconds: float = 120.0
    max_retries: int = 3

    def resolved_model(self) -> str:
        """Return the configured model, or this provider's default."""
        return self.model or DEFAULT_LLM_MODELS[self.provider]

    def resolved_api_key(self) -> str:
        """Return the API key, consulting conventional env vars as a fallback."""
        return _resolve_key(self.provider, self.api_key)

    def require_api_key(self) -> str:
        """Return the API key, raising if the provider needs one and none is set."""
        key = self.resolved_api_key()
        if not key and self.provider != "ollama":
            names = " or ".join(_PROVIDER_KEY_ENV.get(self.provider, ()))
            raise ConfigurationError(
                f"No API key for LLM provider '{self.provider}'. "
                f"Set {names}, or llm.api_key in {CONFIG_FILE}."
            )
        return key


class EmbeddingSettings(BaseModel):
    """Embedding provider settings.

    @param dimensions - Pinned vector width. Left unset it is resolved from
        KNOWN_EMBEDDING_DIMENSIONS; an unknown model must state it explicitly
        rather than have one guessed.
    """

    provider: EmbeddingProviderName = "openai"
    model: str = ""
    dimensions: int | None = None
    base_url: str = ""
    api_key: SecretStr = SecretStr("")
    batch_size: int = 256
    timeout_seconds: float = 120.0
    max_retries: int = 3
    namespace_collections: bool = True

    def resolved_model(self) -> str:
        """Return the configured model, or this provider's default."""
        return self.model or DEFAULT_EMBEDDING_MODELS[self.provider]

    def resolved_dimensions(self) -> int:
        """Return the pinned vector width for the configured model.

        @returns Dimensionality
        @raises ConfigurationError - Model is unknown and no dimensions were set
        """
        if self.dimensions is not None:
            if self.dimensions <= 0:
                raise ConfigurationError(
                    f"embedding.dimensions must be positive, got {self.dimensions}."
                )
            return self.dimensions
        model = self.resolved_model()
        known = KNOWN_EMBEDDING_DIMENSIONS.get(model)
        if known is None:
            raise ConfigurationError(
                f"Unknown embedding model '{model}' — its dimensionality cannot be "
                f"inferred. Set embedding.dimensions explicitly in {CONFIG_FILE} "
                f"(or TRIAGE_EMBEDDING__DIMENSIONS)."
            )
        return known

    def collection_namespace(self) -> str:
        """Return the suffix that scopes vector collections to this model.

        Vectors from different models are not comparable, so each model gets its
        own collection rather than silently colliding with an existing one.
        """
        if not self.namespace_collections:
            return ""
        return f"{_slug(self.resolved_model())}_{self.resolved_dimensions()}"

    def resolved_api_key(self) -> str:
        """Return the API key, consulting conventional env vars as a fallback."""
        return _resolve_key(self.provider, self.api_key)

    def require_api_key(self) -> str:
        """Return the API key, raising if the provider needs one and none is set."""
        key = self.resolved_api_key()
        if not key and self.provider != "ollama":
            names = " or ".join(_PROVIDER_KEY_ENV.get(self.provider, ()))
            raise ConfigurationError(
                f"No API key for embedding provider '{self.provider}'. "
                f"Set {names}, or embedding.api_key in {CONFIG_FILE}."
            )
        return key


class OllamaSettings(BaseModel):
    """Ollama runtime settings, used when either provider is set to "ollama".

    Model names live on `llm` and `embedding`, like every other provider's.
    """

    base_url: str = "http://localhost:11434"


class QdrantSettings(BaseModel):
    """Qdrant vector database settings."""

    url: str = "http://localhost:6333"
    collection_prefix: str = "triage"


class Settings(BaseSettings):
    """Root application settings.

    Sources, highest priority first: init kwargs, env vars (TRIAGE_ prefix,
    "__" for nesting), ~/.triage/config.yaml, field defaults.
    """

    model_config = SettingsConfigDict(
        env_prefix="TRIAGE_",
        env_nested_delimiter="__",
        env_file=(_REPO_ENV, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm: LLMSettings = LLMSettings()
    embedding: EmbeddingSettings = EmbeddingSettings()
    ollama: OllamaSettings = OllamaSettings()
    qdrant: QdrantSettings = QdrantSettings()
    verbose: bool = False

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Order the settings sources so env vars outrank the YAML file.

        CONFIG_FILE is read at call time so tests can patch it.
        """
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            YamlConfigSettingsSource(settings_cls, yaml_file=CONFIG_FILE),
            file_secret_settings,
        )

    @classmethod
    def load(cls) -> Settings:
        """Build settings from the full source chain."""
        return cls()


def get_settings() -> Settings:
    """Factory for the application settings singleton."""
    return Settings.load()
