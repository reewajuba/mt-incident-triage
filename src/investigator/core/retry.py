"""Bounded exponential backoff for remote provider calls.

Every network call to a model provider goes through `with_retry`. Providers
rate-limit, time out and fail transiently; without backoff a single 429 aborts
an entire indexing run, and a run that dies two thirds of the way through is
indistinguishable to the caller from one that never started.

Adapters supply the classification, because only they know their SDK's
exception types. This module owns the timing and nothing else — which is what
keeps provider names out of the layers above.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import structlog

logger = structlog.get_logger(__name__)

@dataclass(frozen=True)
class RetryPolicy:
    """How many times to retry a remote call, and how long to wait.

    @param attempts - Total tries including the first; 1 disables retrying
    @param base_delay - Seconds before the first retry, doubled thereafter
    @param max_delay - Ceiling on any single wait
    """

    attempts: int = 5
    base_delay: float = 1.0
    max_delay: float = 60.0


DEFAULT_POLICY = RetryPolicy()


class RetryExhaustedError(RuntimeError):
    """Raised when every attempt failed. The final provider error is the cause."""


async def with_retry[T](
    operation: Callable[[], Awaitable[T]],
    *,
    is_retryable: Callable[[Exception], bool],
    policy: RetryPolicy = DEFAULT_POLICY,
    retry_after: Callable[[Exception], float | None] | None = None,
    describe: str = "provider call",
) -> T:
    """Run an async operation, retrying transient failures with backoff.

    @param operation - Zero-argument coroutine function to run
    @param is_retryable - True when the exception is worth another attempt
    @param policy - Attempt count and delay bounds
    @param retry_after - Optional server-suggested delay, in seconds, read off
        the exception; honoured when it is longer than the computed backoff
    @param describe - Short label used in log lines
    @returns Whatever the operation returns
    @raises RetryExhaustedError - Every attempt failed on a retryable error
    """
    last: Exception | None = None

    for attempt in range(1, policy.attempts + 1):
        try:
            return await operation()
        except Exception as exc:  # noqa: BLE001 — classification is the caller's
            last = exc
            if not is_retryable(exc) or attempt == policy.attempts:
                break

            backoff = min(policy.base_delay * (2 ** (attempt - 1)), policy.max_delay)
            suggested = retry_after(exc) if retry_after else None
            delay = max(backoff, suggested or 0.0)
            # Jitter so parallel batches do not retry in lockstep.
            delay = min(delay + random.uniform(0, delay * 0.1), policy.max_delay)

            logger.warning(
                "provider_call_retrying",
                operation=describe,
                attempt=attempt,
                of=policy.attempts,
                sleeping=round(delay, 1),
                error=f"{type(exc).__name__}: {exc}"[:200],
            )
            await asyncio.sleep(delay)

    raise RetryExhaustedError(
        f"{describe} failed after {policy.attempts} attempts "
        f"({type(last).__name__}: {last})"
    ) from last
