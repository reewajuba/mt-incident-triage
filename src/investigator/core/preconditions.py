"""One taxonomy of user-facing failure conditions, rendered two ways.

A missing API key and a stopped database are conditions with a known remedy,
not crashes. The CLI renders them as an exit code and a message; the MCP server
renders the same conditions as a JSON envelope. Classifying them in one place
is what stops the two boundaries drifting apart — and a drifting second copy of
this rule is how an agent ends up being told "no matches" when the real answer
is "the service is down".

Only the classification lives here. Neither rendering does.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import httpx

from investigator.core.config import ConfigurationError
from investigator.core.embeddings import EmbeddingDimensionError
from investigator.core.llm import StructuredOutputError
from investigator.core.vectordb import VectorDimensionMismatchError

# Exit codes distinguish "you must change configuration" from "the run failed".
EXIT_CONFIG = 2
EXIT_DATA = 3
EXIT_RUN = 1


class Condition(StrEnum):
    """What went wrong, in terms a caller can act on."""

    CONFIG = "config"
    DIMENSION_MISMATCH = "dimension_mismatch"
    SERVICE_UNAVAILABLE = "service_unavailable"
    FAILED = "failed"


@dataclass(frozen=True)
class Precondition:
    """A classified failure, with the remedy and the exit code that suit it.

    @param condition - Machine-readable category
    @param summary - What is wrong, in one line
    @param remedy - What the caller should do about it
    @param exit_code - Process exit status when a CLI renders this
    """

    condition: Condition
    summary: str
    remedy: str
    exit_code: int

    @property
    def code(self) -> str:
        return self.condition.value


def connect_error(exc: BaseException) -> httpx.ConnectError | None:
    """Find a connection failure anywhere in an exception chain.

    Client libraries wrap the original error (qdrant-client wraps httpx), so the
    useful cause is often several links down.

    @param exc - The exception to walk
    @returns The underlying connect error, or None
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, httpx.ConnectError | httpx.ConnectTimeout):
            return current  # type: ignore[return-value]
        current = current.__cause__ or current.__context__
    return None


def classify(exc: BaseException) -> Precondition | None:
    """Categorise an exception, or None when it is not a known condition.

    None means the caller should let the exception propagate: an unrecognised
    failure is a bug, and dressing it up as a remedy would hide it.

    @param exc - The exception raised by an operation
    @returns The matching Precondition, or None
    """
    if isinstance(exc, ConfigurationError):
        return Precondition(
            condition=Condition.CONFIG,
            summary=str(exc),
            remedy="Fix the configuration or set the missing environment variable.",
            exit_code=EXIT_CONFIG,
        )

    if isinstance(exc, VectorDimensionMismatchError | EmbeddingDimensionError):
        return Precondition(
            condition=Condition.DIMENSION_MISMATCH,
            summary=str(exc),
            remedy=(
                "The stored vectors were written by a different embedding model. "
                "Set embedding.model back, or drop the collection (make reset-index) "
                "and rebuild the vectors for the active model."
            ),
            exit_code=EXIT_DATA,
        )

    # Matched on the type, not on words in the message. This branch was first
    # written as `"JSON" in str(exc)`, which silently failed to catch the empty
    # reply it existed for — that message never mentions JSON.
    if isinstance(exc, StructuredOutputError):
        return Precondition(
            condition=Condition.FAILED,
            summary=f"The model did not return usable structured output. {exc}",
            remedy=(
                "Raise llm.max_tokens — a reasoning model spends it on thinking "
                "as well as output. Failing that, review a smaller range or "
                "choose a different model."
            ),
            exit_code=EXIT_RUN,
        )

    if (connect := connect_error(exc)) is not None:
        url = connect.request.url if connect.request is not None else "the service"
        return Precondition(
            condition=Condition.SERVICE_UNAVAILABLE,
            summary=f"Cannot reach {url}.",
            # Deliberately names no provider: core must not, and the user
            # knows which runtime they configured. `make dev-infra` is a
            # target, not a vendor.
            remedy=(
                "Start the service. `make dev-infra` starts the databases; "
                "a local inference runtime must be started separately."
            ),
            exit_code=EXIT_RUN,
        )

    return None
