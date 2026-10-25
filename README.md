# investigator

A cross-service incident investigator for the notification platform. It takes
a ticket, gathers evidence from Elasticsearch with read-only tools, looks up the
contracts for the operation involved, checks past reports for the same gap,
verifies a hypothesis and writes a report. A human approves before anything
leaves the machine.

The plan, decisions and phases are in
`../devbrain/docs/PLAN_investigator.md`. This repo is at **phase 0**: the
scaffold and the operation catalog.

## The chain the catalog encodes

```
GraphQL mutation name            mtf-graphql-schema/src/schemas/**/*.graphql
  = source.operation
        │
        ▼
enricher  key: "<operation>"     mt-audit-log-resolver-service/src/enrichment/enrichers/**/*.enricher.ts
  resolveRoutingKey → 'a.b.c'
        │
        ▼
trigger row  routingKey: 'a.b.c' mt-notification-service/src/config/database/trigger-registry.seed.data.ts
  templateKey: 'notifX'
        │
        ▼
template map  notifX: {...}      mtf-emailer/src/mappers/templateKeyMap.js
```

Every hop has a key, so this is a lookup, not a search.

## Use

```bash
make install
.venv/bin/investigator catalog build            # reads workspace.yaml, writes ~/.investigator/catalog.json
.venv/bin/investigator catalog lookup createPrivateTags
.venv/bin/investigator catalog stats
make check
```

`workspace.yaml` names the platform folder and, per repo, the contract paths
the builder parses. Paths in the catalog are relative to that folder.

## Known gaps after phase 0

- Only operations that pass through an enricher with a `key:` are routed.
  Scheduler, cron, Auth0 and BYOF compliance events set their routing key in
  handlers the builder does not parse yet, so 44 of the 80 trigger rows show as
  "unrouted". `catalog stats` prints the number; phase 1 adds those parsers.
- The notification service has routing-key aliases
  (`src/utils/routing-key-alias.utils.ts`) that the join does not apply yet.
- `investigator.core` is copied from devbrain and is not strict-mypy clean;
  the gate types only the code written here until that is fixed.
