"""The operation catalog: tier-2 retrieval.

Every hop in the notification chain has a key (operation name, routing key,
template key), so a contract is found by lookup, never by similarity search.
"""

from investigator.catalog.build import build_catalog
from investigator.catalog.models import (
    Catalog,
    Enricher,
    GraphQLOperation,
    OperationEntry,
    RepoSpec,
    TemplateMapping,
    TriggerRow,
    Workspace,
)

__all__ = [
    "Catalog",
    "Enricher",
    "GraphQLOperation",
    "OperationEntry",
    "RepoSpec",
    "TemplateMapping",
    "TriggerRow",
    "Workspace",
    "build_catalog",
]
