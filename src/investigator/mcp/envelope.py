"""One response shape for every tool, success or failure.

An agent cannot see a traceback and cannot act on one. It can act on a named
condition and a remedy — so every failure crosses the wire as data, classified
by the same taxonomy the CLI renders as an exit code.

The rule this exists to enforce: an empty result and an unavailable service must
never look the same. `{"ok": true, "results": []}` means "searched, found
nothing". A missing precondition is always `ok: false`.
"""

from __future__ import annotations

from typing import Any

import structlog

from investigator.core.preconditions import Condition, Precondition, classify

logger = structlog.get_logger(__name__)


def ok(results: Any, **meta: Any) -> dict[str, Any]:
    """Build a success envelope.

    @param results - Whatever the tool produced
    @param meta - Context an agent may want: counts, model, collection
    @returns The envelope
    """
    return {"ok": True, "results": results, "meta": meta}


def err(
    precondition: Precondition,
    *,
    detail: str = "",
) -> dict[str, Any]:
    """Build a failure envelope from a classified condition.

    @param precondition - The classified condition
    @param detail - Optional specifics, e.g. which collection was missing
    @returns The envelope
    """
    error: dict[str, Any] = {
        "code": precondition.code,
        "precondition": precondition.summary,
        "remedy": precondition.remedy,
    }
    if detail:
        error["detail"] = detail
    return {"ok": False, "error": error}


def from_exception(exc: BaseException, *, tool: str) -> dict[str, Any]:
    """Turn an exception into a failure envelope.

    An unrecognised exception is still reported as data rather than raised
    across the wire — but it is reported as `failed` with its type, not dressed
    up as a precondition with a remedy that would not help.

    @param exc - The exception a tool raised
    @param tool - Tool name, for the log line
    @returns The envelope
    """
    precondition = classify(exc)
    if precondition is not None:
        logger.info("tool_precondition", tool=tool, code=precondition.code)
        return err(precondition)

    logger.warning("tool_failed", tool=tool, error=f"{type(exc).__name__}: {exc}")
    return {
        "ok": False,
        "error": {
            "code": Condition.FAILED.value,
            "precondition": f"{type(exc).__name__}: {exc}",
            "remedy": "This is unexpected. Check the Investigator logs on stderr.",
        },
    }
