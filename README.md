# mt-incident-triage

First-pass incident triage for the notification platform. It takes
a ticket, gathers evidence from Elasticsearch with read-only tools, looks up the
contracts for the operation involved, checks past reports for the same gap,
verifies a hypothesis and writes a report. A human approves before anything
leaves the machine.

The plan, decisions and phases are in `docs/PLAN.md`. Built so far: **phase 0** (the
operation catalog), **phase 1** (read-only log search, chat, MCP `search_logs`) and
**phase 2** (one event across services: `timeline`, its Expected chain and Gaps, the
Timeline page, secret redaction). Phase 3, the LangGraph triage graph, is next.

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

1. Log in to Dashboards in **Chrome** (macOS). The tool reads that session from Chrome's
   own cookie store: only the cookies for the Dashboards host, decrypted with the
   "Chrome Safe Storage" key from the Keychain (macOS asks once for permission), never
   logged. When the session expires, open Dashboards in Chrome and log in again.
   Chrome writes new cookies to disk within about 30 s of a login.

   If Chrome has no session, the tool falls back to a cookie file: in DevTools → Network,
   copy the `cookie` request header of any `_dashboards/api/...` request and save it
   **with an editor** (never in a chat) as one line in `~/.triage/opensearch-session.header`:
   `Cookie: <value>` (then `chmod 600` the file). It lasts a few hours.
   `TRIAGE_COOKIE_SOURCE=chrome` or `=file` forces one source (default `auto`: Chrome, then file).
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
   Add `--html` to also write the Timeline page and open it in the browser:
   ```bash
   .venv/bin/triage timeline -c <correlation-id> --html
   .venv/bin/triage timeline -c <correlation-id> -t B-2 --last 1d --html   # a scheduled run
   ```
   The page shows, for each Timeline in the trace:
   - a header: correlation id (the one you asked is marked), trace_id, line count,
     time span, and where the Expected chain came from (Operation, trigger code or
     email template);
   - the Expected chain as one row for the trunk and one per channel branch, each Hop
     coloured **reached** (a line proves it), **implied** (not seen, but a later Hop
     on the same path proves it), **gap** (the Gap) or **unreached** (after a Gap);
   - the Gaps with the document id of the last line that proves the Hop before them,
     or "No Gap"; notes when the trace was cut at 500 lines;
   - every line in a table with one column per service (mtconnect-api, resolver,
     notification, emailer), oldest first: time, level, Hop badge, headline and
     `index/document id`. Hop lines are green, errors red; a checkbox shows only
     the lines that prove a Hop.

   It is one HTML file: no server, no scripts, nothing loaded from the network (a
   Content-Security-Policy blocks it). Log text is escaped and secrets masked; emails
   are kept, so the file holds customer data. Pages go to `~/.triage/timelines/`
   (`<UTC time>-<id>.html`, mode 600). Do not share or commit them.
5. From Claude Code or Cursor: the MCP server `triage-mcp` (stdio) exposes `search_logs`
   and `timeline`.

Services, deployments and indices are in `src/triage/logs/logs.yaml`. Index names do
not match services, so the tool filters by Kubernetes deployment name. The app JSON is
not parsed on the cluster: correlation id, level, user and org match as phrases in
`message`. Each run is saved to `~/.triage/snapshots/logs/` (raw lines, outside the repo).

## Known gaps after phase 0

- Only operations that pass through an enricher with a `key:` are routed.
  Scheduler, cron, Auth0 and BYOF compliance events set their routing key in
  handlers the builder does not parse yet, so 59 of the 95 trigger rows show as
  "unrouted" (catalog of 30 Nov). `catalog stats` prints the number. `timeline` still
  finds their Expected chain from the trigger code or email template it logs.
- The notification service has routing-key aliases
  (`src/utils/routing-key-alias.utils.ts`) that the join does not apply yet.
- `triage.core` is copied from devbrain and is not strict-mypy clean;
  the gate types only the code written here until that is fixed.
