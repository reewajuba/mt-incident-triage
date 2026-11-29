"""The service map: which deployment and index each service logs to, per env.

Index names on the cluster do not match services, so a service is selected by
its Kubernetes deployment name. The map lives in `logs.yaml` beside this file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

DEFAULT_MAP = Path(__file__).with_name("logs.yaml")

HopName = Literal[
    "RAW_PUBLISHED",
    "ENRICHED",
    "DISPATCH_INBOUND",
    "NOTIFICATION_CREATED",
    "BEACON_SENT",
    "EMAIL_PUBLISHED",
    "EMAIL_SENT",
    "DLQ",
]


class UnknownServiceError(ValueError):
    """A service name or env that the map does not know."""


class Dashboards(BaseModel):
    """Where Discover links point."""

    base_url: str
    index_pattern_id: str
    tls_name: str | None = None


class HopRule(BaseModel):
    """A log line whose headline starts with `starts_with` proves the service reached `hop`."""

    hop: HopName
    starts_with: str


class Service(BaseModel):
    """One service's log location."""

    aliases: list[str] = []
    logger: str
    correlation_key: str
    indices: list[str]
    deployments: dict[str, str]
    # True when the service prints one event over many lines (util.inspect) and the
    # shipper stores each line as its own document; the tool joins them back.
    multiline: bool = False
    hops: list[HopRule] = []

    def hop_of(self, headline: str) -> str:
        """The Hop a log line proves, or "" when it proves none.

        @param headline - The line's headline (its message text)
        @returns The Hop name, or ""
        """
        return next((r.hop for r in self.hops if headline.startswith(r.starts_with)), "")


class ServiceMap(BaseModel):
    """All services the log tool can query."""

    dashboards: Dashboards
    services: dict[str, Service]

    @classmethod
    def load(cls, path: Path | None = None) -> ServiceMap:
        """Read the map from YAML.

        @param path - Map file; defaults to the packaged logs.yaml
        @returns The parsed map
        """
        data = yaml.safe_load((path or DEFAULT_MAP).read_text(encoding="utf-8"))
        return cls.model_validate(data)

    def resolve(self, name: str) -> str:
        """Return the canonical service name for a name or alias.

        @param name - Canonical name or alias, any case
        @returns The canonical name
        @raises UnknownServiceError - No service has that name or alias
        """
        key = name.strip().lower()
        for canonical, svc in self.services.items():
            if key == canonical or key in (a.lower() for a in svc.aliases):
                return canonical
        known = ", ".join(sorted(self.services))
        raise UnknownServiceError(f"unknown service {name!r}; known: {known}")

    def deployment(self, service: str, env: str) -> str:
        """Return the deployment name of a service in an env.

        @param service - Canonical service name
        @param env - Environment, e.g. "preprod"
        @returns The Kubernetes deployment name
        @raises UnknownServiceError - The service has no deployment in that env
        """
        deployments = self.services[service].deployments
        if env not in deployments:
            envs = ", ".join(sorted(deployments))
            raise UnknownServiceError(f"{service} has no deployment in {env!r}; envs: {envs}")
        return deployments[env]
