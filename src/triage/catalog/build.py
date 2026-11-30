"""Build the catalog by parsing the four contract sources.

Each parser is a line-oriented regex pass. The sources are code, not data
files, so a full parser would be brittle for no gain: the shapes we need are
one declaration per line and a handful of string literals.
"""

from __future__ import annotations

import re
from pathlib import Path

import structlog

from triage.catalog.models import (
    Catalog,
    Enricher,
    GraphQLOperation,
    OperationEntry,
    TemplateMapping,
    TriggerRow,
    Workspace,
)

log = structlog.get_logger(__name__)

# Repos that own each hop. Declared once so the builder is data-driven from
# workspace.yaml and a renamed repo is a one-line change here.
SCHEMA_REPO = "mtf-graphql-schema"
RESOLVER_REPO = "mt-audit-log-resolver-service"
NOTIFICATION_REPO = "mt-notification-service"
EMAILER_REPO = "mtf-emailer"

_GQL_BLOCK = re.compile(r"^\s*(?:extend\s+)?type\s+(Mutation|Query)\b")
_GQL_FIELD = re.compile(r"^\s+([A-Za-z_][A-Za-z0-9_]*)\s*[(:]")
_ENRICHER_KEY = re.compile(r"""\bkey:\s*["']([A-Za-z0-9_]+)["']""")
_ROUTING_LITERAL = re.compile(r"""["']([a-z0-9_]+(?:\.[a-z0-9_]+)+)["']""")
_STATE_LITERAL = re.compile(r"""operationState\s*===?\s*["']([a-z_]+)["']""")
_RAW_PREFIX = re.compile(r"""rawRoutingPrefix[^\n]*?["']([a-z0-9_.]+)["']""")
_SEED_FIELD = re.compile(r"""^\s*(triggerCode|eventCode|routingKey|templateKey):\s*$""")
_SEED_KV = re.compile(r"""^\s*(triggerCode|eventCode|routingKey|templateKey):\s*["']([^"']*)["']""")
_SEED_VALUE_ONLY = re.compile(r"""^\s*["']([^"']*)["'],?\s*$""")
_SEED_CHANNEL = re.compile(r"""^\s*(inAppEnabled|emailEnabled|pushEnabled):\s*(true|false)""")
_TEMPLATE_KEY = re.compile(r"""^\s{4}([A-Za-z0-9_]+):\s*\{""")


def parse_graphql(ws: Workspace) -> dict[str, GraphQLOperation]:
    ops: dict[str, GraphQLOperation] = {}
    for file in ws.contract_glob(SCHEMA_REPO, "graphql_schemas"):
        block: str | None = None
        for lineno, line in enumerate(file.read_text().splitlines(), start=1):
            m = _GQL_BLOCK.match(line)
            if m:
                block = m.group(1)
                continue
            if block and line.startswith("}"):
                block = None
                continue
            if block:
                f = _GQL_FIELD.match(line)
                if f and f.group(1) not in ops:
                    ops[f.group(1)] = GraphQLOperation(
                        name=f.group(1), kind=block, file=ws.relative(file), line=lineno
                    )
    return ops


def _routing_keys_after(text: str, anchor: str = "resolveRoutingKey") -> list[str]:
    """String literals that look like routing keys, from the anchor to the next property."""
    start = text.find(anchor)
    if start < 0:
        return []
    tail = text[start:]
    # Stop at the next top-level property of the enricher object (two-space indent).
    end = re.search(r"\n  [A-Za-z_]+\s*:", tail)
    segment = tail[: end.start()] if end else tail
    seen: list[str] = []
    for key in _ROUTING_LITERAL.findall(segment):
        if key not in seen:
            seen.append(key)
    return seen


def parse_enrichers(ws: Workspace) -> dict[str, Enricher]:
    enrichers: dict[str, Enricher] = {}
    for file in ws.contract_glob(RESOLVER_REPO, "enrichers"):
        text = file.read_text()
        for m in _ENRICHER_KEY.finditer(text):
            operation = m.group(1)
            line = text.count("\n", 0, m.start()) + 1
            if operation in enrichers:
                log.warning("duplicate enricher key", operation=operation, file=ws.relative(file))
                continue
            enrichers[operation] = Enricher(
                operation=operation,
                file=ws.relative(file),
                line=line,
                routing_keys=_routing_keys_after(text[m.start() :]),
                states=sorted(set(_STATE_LITERAL.findall(text))),
            )
    return enrichers


def parse_raw_prefix(ws: Workspace) -> str | None:
    for file in ws.contract_glob(RESOLVER_REPO, "raw_routing_config"):
        m = _RAW_PREFIX.search(file.read_text())
        if m:
            return m.group(1)
    return None


def parse_trigger_seed(ws: Workspace) -> list[TriggerRow]:
    rows: list[TriggerRow] = []
    for file in ws.contract_glob(NOTIFICATION_REPO, "trigger_seed"):
        current: dict[str, str] = {}
        start_line = 0
        pending: str | None = None
        for lineno, line in enumerate(file.read_text().splitlines(), start=1):
            if pending:
                v = _SEED_VALUE_ONLY.match(line)
                if v:
                    current[pending] = v.group(1)
                pending = None
                continue
            channel = _SEED_CHANNEL.match(line)
            if channel:
                current[channel.group(1)] = channel.group(2)
            kv = _SEED_KV.match(line)
            if kv:
                if kv.group(1) == "triggerCode":
                    start_line = lineno
                current[kv.group(1)] = kv.group(2)
            else:
                f = _SEED_FIELD.match(line)
                if f:
                    pending = f.group(1)
            if line.strip().startswith("}") and "triggerCode" in current:
                rows.append(
                    TriggerRow(
                        trigger_code=current["triggerCode"],
                        event_code=current.get("eventCode", ""),
                        routing_key=current.get("routingKey", ""),
                        template_keys=[
                            t.strip()
                            for t in current.get("templateKey", "").split("/")
                            if t.strip()
                        ],
                        file=ws.relative(file),
                        line=start_line,
                        in_app=current.get("inAppEnabled") == "true",
                        email=current.get("emailEnabled") == "true",
                        push=current.get("pushEnabled") == "true",
                    )
                )
                current = {}
    return rows


def parse_template_map(ws: Workspace) -> dict[str, TemplateMapping]:
    mappings: dict[str, TemplateMapping] = {}
    for file in ws.contract_glob(EMAILER_REPO, "template_map"):
        for lineno, line in enumerate(file.read_text().splitlines(), start=1):
            m = _TEMPLATE_KEY.match(line)
            if m and m.group(1) not in mappings:
                mappings[m.group(1)] = TemplateMapping(
                    template_key=m.group(1), file=ws.relative(file), line=lineno
                )
    return mappings


def build_catalog(ws: Workspace) -> Catalog:
    graphql = parse_graphql(ws)
    enrichers = parse_enrichers(ws)
    raw_prefix = parse_raw_prefix(ws)
    triggers = parse_trigger_seed(ws)
    templates = parse_template_map(ws)
    by_routing: dict[str, list[TriggerRow]] = {}
    for row in triggers:
        by_routing.setdefault(row.routing_key, []).append(row)

    operations: dict[str, OperationEntry] = {}
    routed: set[str] = set()
    for name in sorted(set(graphql) | set(enrichers)):
        enricher = enrichers.get(name)
        keys = enricher.routing_keys if enricher else []
        rows = [r for k in keys for r in by_routing.get(k, [])]
        routed.update(r.trigger_code for r in rows)
        tpl: list[TemplateMapping] = []
        for r in rows:
            for t in r.template_keys:
                if t in templates and templates[t] not in tpl:
                    tpl.append(templates[t])
        operations[name] = OperationEntry(
            operation=name,
            graphql=graphql.get(name),
            raw_routing_key=f"{raw_prefix}.{name}" if raw_prefix else None,
            enricher=enricher,
            routing_keys=keys,
            triggers=rows,
            templates=tpl,
        )
    log.info(
        "catalog built",
        operations=len(operations),
        graphql=len(graphql),
        enrichers=len(enrichers),
        triggers=len(triggers),
        templates=len(templates),
    )
    return Catalog(
        group=ws.group,
        root=ws.root,
        operations=operations,
        unrouted_triggers=[r for r in triggers if r.trigger_code not in routed],
    )


def default_catalog_path() -> Path:
    from triage.core.config import TRIAGE_DIR

    return TRIAGE_DIR / "catalog.json"
