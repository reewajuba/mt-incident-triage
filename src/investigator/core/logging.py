"""Structured logging setup via structlog."""

import logging
import sys

import structlog


def setup_logging(*, verbose: bool = False) -> None:
    """Configure structlog with console rendering.

    @param verbose - If True, sets level to DEBUG; otherwise INFO.
    """
    log_level = logging.DEBUG if verbose else logging.INFO

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.dev.set_exc_info,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.dev.ConsoleRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Get a named logger instance.

    @param name - The logger name, typically __name__ of the calling module.
    @returns A bound structlog logger.
    """
    return structlog.get_logger(name)
