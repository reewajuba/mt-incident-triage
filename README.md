# mt-incident-triage

First-pass incident triage for the notification platform. It takes
a ticket, gathers evidence from Elasticsearch with read-only tools, looks up the
contracts for the operation involved, checks past reports for the same gap,
verifies a hypothesis and writes a report. A human approves before anything
leaves the machine.

The plan, decisions and phases are in `docs/PLAN.md`. This repo has **phase 0** (the
scaffold and the operation catalog) and **phase 1** in progress: read-only log search and chat.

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
.venv/bin/triage catalog build            # reads workspace.yaml, reads workspace.yaml, writes ~/.triage/catalog.json
.venv/bin/triage catalog lookup createPrivateTags
.venv/bin/triage catalog stats
make check
```

`workspace.yaml` names the platform folder (`root: ..`, this repo lives inside it) and, per repo, the contract paths
the builder parses. Paths in the catalog are relative to that folder.

## Search the logs (phase 1, read-only)

Pre-prod OpenSearch, through the Dashboards console proxy. Only `_search`, `_count`,
`_field_caps`, `_mapping` and `_cat/indices` are allowed, always as `GET`.

1. Log in to Dashboards in the browser. In DevTools → Network, copy the `cookie` request
   header of any `_dashboards/api/...` request. Save it **with an editor** (never in a chat)
   as one line in `~/.triage/opensearch-session.header`:
   `Cookie: <value>` (then `chmod 600` the file). It lasts a few hours.
2. Search with flags:
   ```bash
   .venv/bin/triage logs -s notification -e preprod --last 30m -l error
   .venv/bin/triage logs -s resolver -c <correlation-id> --last 1d --oldest-first
   .venv/bin/triage logs -s emailer --show-query     # print the query, send nothing
   ```
3. Or ask in plain words (needs an LLM key, e.g. `OPENAI_API_KEY`, or `llm:` in
   `~/.triage/config.yaml`):
   ```bash
   make chat
   you> errors in the resolver in preprod in the last hour
   you> only the ones mentioning csv
   you> explain
   ```
4. One event across all services (phase 2): from a correlation id, the tool finds the
   OpenTelemetry trace it ran in and shows every line of that trace, one Timeline per
   correlation id, each line with its `[index/document id]`:
   ```bash
   .venv/bin/triage timeline -c <correlation-id>          # last 24 h
   .venv/bin/triage timeline --trace <trace_id> --last 7d
   ```
   Each Timeline lists the Hops it reached (`logs.yaml` maps the log line that proves
   each), its Operation's Expected chain from the catalog (`triage catalog build`), and
   the Gap: the first expected Hop after the furthest one observed.
   Add `--html` to also open the Timeline page in the browser: one column per service,
   the Expected chain with its Gaps marked, and a switch to show only Hop lines. Pages
   are saved to `~/.triage/timelines/` (secrets masked, emails kept; do not share).
5. From Claude Code or Cursor: the MCP server `triage-mcp` (stdio) exposes `search_logs`
   and `timeline`.

Services, deployments and indices are in `src/triage/logs/logs.yaml`. Index names do
not match services, so the tool filters by Kubernetes deployment name. The app JSON is
not parsed on the cluster: correlation id, level, user and org match as phrases in
`message`. Each run is saved to `~/.triage/snapshots/logs/` (raw lines, outside the repo).

## Known gaps after phase 0

- Only operations that pass through an enricher with a `key:` are routed.
  Scheduler, cron, Auth0 and BYOF compliance events set their routing key in
  handlers the builder does not parse yet, so 44 of the 80 trigger rows show as
  "unrouted". `catalog stats` prints the number; phase 1 adds those parsers.
- The notification service has routing-key aliases
  (`src/utils/routing-key-alias.utils.ts`) that the join does not apply yet.
- `triage.core` is copied from devbrain and is not strict-mypy clean;
  the gate types only the code written here until that is fixed.
