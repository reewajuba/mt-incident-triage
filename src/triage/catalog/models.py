"""Catalog data model.

Paths are stored relative to the workspace root so a catalog built on one
machine reads the same on another clone of the platform folder.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class RepoSpec(BaseModel):
    """One service repository as declared in workspace.yaml."""

    url: str
    base: str
    role: str = ""
    contracts: dict[str, str] = Field(default_factory=dict)


class Workspace(BaseModel):
    """The platform folder and the repos it holds."""

    group: str
    root: Path
    repos: dict[str, RepoSpec]

    @classmethod
    def load(cls, path: Path) -> Workspace:
        """Read a manifest. A relative `root` is taken from the manifest's directory."""
        ws = cls.model_validate(yaml.safe_load(path.read_text()))
        if not ws.root.is_absolute():
            ws.root = (path.resolve().parent / ws.root).resolve()
        return ws

    def contract_glob(self, repo: str, kind: str) -> list[Path]:
        """Files matching a contract kind for a repo, or [] if not declared."""
        spec = self.repos.get(repo)
        if spec is None or kind not in spec.contracts:
            return []
        pattern = spec.contracts[kind]
        base = self.root / repo
        return sorted(p for p in base.glob(pattern) if p.is_file())

    def relative(self, path: Path) -> str:
        return str(path.relative_to(self.root))


class GraphQLOperation(BaseModel):
    name: str
    kind: str  # Mutation | Query
    file: str
    line: int


class Enricher(BaseModel):
    operation: str
    file: str
    line: int
    routing_keys: list[str] = Field(default_factory=list)
    states: list[str] = Field(default_factory=list)


class TriggerRow(BaseModel):
    trigger_code: str
    event_code: str
    routing_key: str
    template_keys: list[str] = Field(default_factory=list)
    file: str
    line: int
    # Channels the trigger notifies on by default (the seed's *Enabled flags).
    in_app: bool = False
    email: bool = False
    push: bool = False


class TemplateMapping(BaseModel):
    template_key: str
    file: str
    line: int


class OperationEntry(BaseModel):
    """Everything the catalog knows about one source.operation."""

    operation: str
    graphql: GraphQLOperation | None = None
    raw_routing_key: str | None = None
    enricher: Enricher | None = None
    routing_keys: list[str] = Field(default_factory=list)
    triggers: list[TriggerRow] = Field(default_factory=list)
    templates: list[TemplateMapping] = Field(default_factory=list)

    @property
    def chain_complete(self) -> bool:
        """True when the operation reaches at least one email template."""
        return bool(self.templates)


STALE_DAYS = 7


class Catalog(BaseModel):
    built_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    group: str
    root: Path
    operations: dict[str, OperationEntry]
    # Rows that no enricher routes to: useful for "what emits this?" questions.
    unrouted_triggers: list[TriggerRow] = Field(default_factory=list)

    def lookup(self, operation: str) -> OperationEntry | None:
        return self.operations.get(operation)

    def by_routing_key(self, routing_key: str) -> list[OperationEntry]:
        return [e for e in self.operations.values() if routing_key in e.routing_keys]

    def contract_files(self) -> set[str]:
        """Relative paths of every contract file referenced in this catalog.

        @returns Unique paths relative to `root`
        """
        files: set[str] = set()
        for entry in self.operations.values():
            if entry.graphql:
                files.add(entry.graphql.file)
            if entry.enricher:
                files.add(entry.enricher.file)
            for row in entry.triggers:
                files.add(row.file)
            for tpl in entry.templates:
                files.add(tpl.file)
        for row in self.unrouted_triggers:
            files.add(row.file)
        return files

    def staleness_warning(
        self,
        *,
        now: datetime | None = None,
        max_age_days: int = STALE_DAYS,
    ) -> str | None:
        """Return a warning if the catalog is old or referenced contract files changed.

        @param now - Current UTC time; defaults to the clock
        @param max_age_days - Warn once the catalog is at least this many days old
        @returns Warning text suggesting `triage catalog build`, or None when fresh
        """
        built = self.built_at if self.built_at.tzinfo else self.built_at.replace(tzinfo=UTC)
        current = now or datetime.now(UTC)
        age_days = int((current - built).total_seconds() // 86400)
        changed = 0
        if self.root.is_absolute() and self.root.is_dir():
            built_ts = built.timestamp()
            for rel in self.contract_files():
                path = self.root / rel
                if path.is_file():
                    if path.stat().st_mtime > built_ts:
                        changed += 1
                elif (self.root / rel.split("/", 1)[0]).is_dir():
                    changed += 1
        reasons: list[str] = []
        if changed:
            reasons.append(f"{changed} contract file(s) changed since {built:%Y-%m-%d}")
        if age_days >= max_age_days:
            reasons.append(f"built {age_days} days ago ({built:%Y-%m-%d})")
        if not reasons:
            return None
        return (
            f"Catalog may be stale ({'; '.join(reasons)}); "
            "run `triage catalog build` to refresh."
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2))

    @classmethod
    def load(cls, path: Path) -> Catalog:
        return cls.model_validate_json(path.read_text())
