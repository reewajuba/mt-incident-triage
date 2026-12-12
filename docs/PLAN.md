# Plan — mt-incident-triage: first-pass incident triage for the notification platform

Drafted 25 Oct 2026. Follows devbrain's `docs/RESEARCH_devbrain_direction.md` (why a manual
knowledge store goes stale) and `docs/PLAN_memory.md` (what DevBrain was cut to).
The conversation that produced this plan measured the real workspace at
`~/workspace/mtf-nextgen`; every number below comes from that measurement.

> **Status, 25 Oct 2026:** phase 0 shipped the same day (commit `49e87c4`,
> then moved into the platform folder and renamed): scaffold, `workspace.yaml`
> for 19 repos, and `catalog build|lookup|stats` resolving 392 operations
> through enricher, trigger registry and template map. Known gaps are in
> that repo's README. Phase 1 is next; §9's questions gate phase 5 only.
>
> **Status, 25 Nov 2026:** DECISION CHANGE to D3 and §8 (see §2). Phase 1 is
> now the read-only log query tool on live logs, with a standalone chat. The old
> phases 1–5 become phases 2–6. §9 questions 1, 2 and 4 are answered from the
> live cluster.
>
> **Status, 28 Nov 2026:** phase 1 done on branch `phase-1-log-search`: log
> search, chat and MCP `search_logs`; split notification events rebuilt; answers
> are a digest of problems; `make eval` passes 12/12 question → `LogQuery` cases.
> DECISION CHANGE to the §5 phase order (see §2): phase 2 is now the cross-service
> tools (`timeline`, `expected_chain`, `find_gap`) over MCP.
>
> **Status, 29 Nov 2026:** phase 2 built on branch `phase-2-timeline-tools`
> (not merged): `trace_id` measured across services; `timeline` (one Timeline per
> correlation id, Hop labels, document refs); redaction of secrets in MCP replies
> and `explain` (emails kept, DECISION CHANGE §2); `expected_chain` and `find_gap`
> (Gap after the furthest Hop; template-based chain when no Operation is named).
> `triage-mcp` is registered locally (`.cursor/mcp.json`, uncommitted). Left: the
> done-criterion eval (10 hand-checked correlation ids).
>
> **Status, 30 Nov 2026:** phase 2 done-criterion met: `make eval-gaps` 9/10. The
> Expected chain is a trunk plus one branch per enabled channel (catalog reads the
> trigger seed's channel flags); trigger codes give the chain for scheduled events.
> Known limit (the one miss): a scheduled run is one trace with thousands of lines
> (06:00 run, 29 Nov: 101 B-2 events, one trace_id); `timeline` fetches a trace's
> first 500 lines, so a late event in it is not reached. Fix later: build the
> Timeline from the events holding the narrowing phrase.
>
> **Status, 30 Nov 2026 (evening):** phase 2 is merged into `main` and pushed
> (review fixes included). Added the Timeline page (DECISION CHANGE §2 and §8):
> `triage timeline --html` writes one standalone HTML file to `~/.triage/timelines/`.
> `make eval-gaps` 10/10: `timeline` reads a trace one service at a time (500 lines
> each), so the resolver's lines of a scheduled run no longer hide the notification
> service's; pre-prod's scheduled run logs no "Dispatch engine message received", so
> the first notification line naming a trigger code proves DISPATCH_INBOUND (owner,
> 30 Nov). The phrase-based Timeline was not needed. `make check`: 103 tests. Left in
> phase 2: one question through `triage-mcp` from Cursor.
>
> **Status, 30 Nov 2026 (late):** phase 2 closed: `timeline` answered from Cursor
> through `triage-mcp`. Phase 3's first graph is built (`triage case run|resume`,
> `src/triage/cases/`): Case bundles record a live run's reads, filled Case and
> Hypotheses; `--replay` reruns it with no cluster or model call. `make eval-cases`
> 10/10: every case replays, pauses, resumes on approval and stores a Report naming
> its Gap; replay costs 0 tokens, recording ~1.2k tokens per case with a Gap. Two
> Reports have a confirmed root cause; the model mostly guesses log phrases the
> services do not write, so checks rarely confirm (next: give it real phrases).
> `make check`: 111 tests.

## 1. The problem

"Customer X did not get email Y" is a recurring question that crosses up to
five services: `mtconnect-api` emits an event, `mt-audit-log-resolver-service`
enriches it, `mt-notification-service` matches a trigger, `mtf-emailer` renders
a template, Auth0 and cron jobs feed the same pipe. Answering it today means
opening Kibana, guessing a correlation id, reading four repos' trigger and
template code, and remembering whether a similar ticket was already fixed on
some branch. `notification-flow-validator`, `captured-events/` and
`mt-events-dashboard`'s replay branch are three hand-built partial answers.

The tool takes a ticket, gathers evidence from Elasticsearch with
read-only tools, looks up the contracts for the operation involved, checks past
reports for the same gap, verifies a hypothesis, and writes a report. A human
approves before anything leaves the machine.

It is also the vehicle for learning five things in the order they are needed:
retrieval, LangGraph, evals, guardrails, security.

## 2. Decisions

Recorded here so they are not relitigated. Change one by writing "DECISION
CHANGE" and the reason.

- **D1 — New repository inside the platform folder, DevBrain's core copied in.** DevBrain's memory
  product stays as it is. The new repo starts from a copy of
  `src/devbrain/core/` (four LLM providers, embeddings, Qdrant store, retry,
  preconditions) and `src/devbrain/mcp/envelope.py`. Same toolchain: Python
  3.12, `uv`, `pytest`, `ruff`, `mypy`. Copy, do not import, so the two
  projects can diverge.
- **D2 — Retrieval is tiered by data shape, not one RAG pipeline.** Logs are
  queried in Elasticsearch. Contracts are a keyed catalog lookup. Only past
  incident reports get full-text search, and embeddings only when the eval
  shows keyword misses. Reasoning in the chat of 25 Oct: the static corpus is
  ~450k tokens with natural keys (`source.service`, `source.operation`,
  `xCorrelationId`); a single run needs ~15k.
- **D3 — Offline first.** Phases 1–4 run on evidence snapshots in the repo.
  Live Elasticsearch arrives in phase 5, behind the tool policy from phase 4.
  This makes every eval reproducible and removes the retention-window problem.
- **D4 — Evals before features.** Each phase names the metric that proves it
  worked. A prompt or retrieval change that lowers the metric fails CI.
- **D5 — CLI first, MCP second, Jira last.** `triage ACC-1234` on the
  terminal; then an MCP tool so Claude Code and Cursor can call it; then an
  optional Jira comment that requires an explicit approval step.
- **D6 — The report corpus writes itself.** Every run stores its report and
  evidence snapshot. That store is the tier-3 corpus. No manual curation.
- **D7 — Hand-rolled eval harness in pytest.** Promptfoo or Inspect AI may be
  trialled in phase 3 as a comparison, not as the foundation. Writing the
  harness is the lesson.

### Decision changes

- **DECISION CHANGE (25 Nov 2026) — D3: live logs first, read-only.** Reason:
  searching the log cluster by hand in Dashboards is the daily pain, and live
  read access was proven on 24 Nov (`.scratch/mt-incident-triage/findings-2026-11-24.md`).
  A new phase 1 builds a read-only log query tool on the live pre-prod
  OpenSearch cluster. The model fills a typed `LogQuery` form (env, services,
  UTC window, correlation id, user/org id, Operation, level, text, limit).
  Plain code compiles it to the query; the model never writes the query. Output:
  the query, a Dashboards link, log lines grouped per service in time order,
  and a follow-up by correlation id that builds a Timeline. Every run is saved
  as a snapshot under `~/.triage/snapshots/` (outside the repo: raw lines may
  hold customer data). Snapshots still feed the offline evals, so D3's
  reproducibility goal stands. Question → `LogQuery` is the first eval.
- **DECISION CHANGE (25 Nov 2026) — §8: a standalone chat is built.** Reason:
  the owner wants one window to ask for logs. `triage chat` is a terminal chat
  on the configured LLM provider (`triage.core.providers.build_llm`). The same
  `LogQuery` form is also an MCP tool (`search_logs`), so Claude Code can call it.
  Log lines are shown raw (owner's choice); the phase-5 redaction step can
  later be switched on in front of the model.
- **DECISION CHANGE (28 Nov 2026) — §5 phase order: cross-service tools before the
  report store.** Reason: after the 25 Nov change, live snapshots are the evidence,
  so a loader over `captured-events/` adds little. The report store would stay
  empty until phase 3 writes reports, and a catalog-only retrieval eval scores 1.0
  by construction. The daily question ("customer X did not get email Y") needs one
  event followed across services and compared with its Expected chain. Cursor,
  calling `triage-mcp`, already supplies the agent loop, so the tools come first
  and the LangGraph graph binds to the same tools in phase 3. Phase 2 below is
  rewritten. The report store (FTS5) moves to phase 3, when the graph writes the
  first reports. The tier-3 retrieval eval moves to phase 4, once there are
  reports to retrieve. Redaction of emails and tokens in tool output moves
  forward from phase 5 to phase 2, because Cursor's model reads it. Dropped: the
  snapshot loader over `captured-events/`.
- **DECISION CHANGE (29 Nov 2026) — phase-2 redaction keeps emails.** Reason: for
  "customer X did not get email Y" the recipient address is evidence the model and
  the engineer need. Redaction masks secrets only: the signing parameters of
  presigned URLs (a live download link until it expires), AWS access key ids, JWTs
  and Bearer tokens, and the values of authorization, cookie, password, secret,
  API-key and token fields. It runs on every MCP reply and on the lines chat
  `explain` sends to the model; the terminal shows raw lines and snapshots stay raw.
- **DECISION CHANGE (30 Nov 2026) — §8: a Timeline page is built.** Reason: a
  Timeline is visual (services side by side, Hops in order, a branch per channel),
  and a scheduled run's trace of hundreds of lines is hard to read as text.
  `triage timeline --html` writes one standalone HTML file (no server, no scripts,
  no new dependency) from the same Timeline, Expected chain and Gaps as the MCP
  reply: one column per service, the chain with each Hop reached, implied, Gap or
  not reached, and a switch to show only lines that prove a Hop. Secrets are masked
  and log text escaped; emails kept. Files go to `~/.triage/timelines/` (mode 600),
  outside the repo. A local `triage ui` (Timeline and report approval) is
  reconsidered after phase 3; LangGraph Studio covers graph debugging.
- **DECISION CHANGE (30 Nov 2026) — phase 3: live by default, replayed from Case
  bundles.** Reason: since 25 Nov live logs come first, and snapshots are one file
  per search, not per run. Phase 3 shape, owner, 30 Nov (grilling round 1, rest on
  the agent's recommendation): the graph is built (Cursor stays the interactive way
  in; the graph is the repeatable, evaluated one). Step 0 removes the duplicated
  window/Timeline/Gap code it would add to. A run starts from a Case (plain words
  plus optional ids and window); `intake` asks the model only for what flags did not
  give. Every live run records its log reads as a Case bundle in
  `~/.triage/cases/<id>/`; `--replay` answers the same reads from it (a read it does
  not hold fails as "not recorded", no cluster call). Windows are absolute so reads
  replay. New dependencies: `langgraph`, `langgraph-checkpoint-sqlite`. `hypothesize`
  uses the configured provider (OmniRoute); tokens per run are logged as cost. First
  graph: intake → timeline (with Gap) → read_contract → similar → hypothesize →
  verify → [interrupt] → report. Terminal approval only; `triage case resume`
  continues a paused run. Only approved Reports are stored (SQLite FTS5,
  `~/.triage/reports.db`). Done: the 10 cases of `evals/gaps.jsonl`, recorded once,
  replay end to end, pause, resume and store a Report naming the eval's Gap. Test
  seams: Case bundle record→replay; the graph with a fake model (pauses, approval
  stores, rejection does not); Report store search.
- **DECISION CHANGE (12 Dec 2026) — tier 3: similar Reports by exact keys, not
  words.** Reason: a Case's Report has keys (the Hop of each Gap, email template,
  trigger codes, Operation), so tier 2's rule holds: exact lookup beats similarity.
  Words matched badly: every Gap sentence says "missing after", every email Report
  names `EMAIL_SENT`, FTS5 splits `B-2` and `EMAIL_SENT`, and a Report's body quoted
  the Reports similar to it. Owner, 12 Dec: `report_keys(report_id, kind, value)`
  beside the FTS5 table; a similar Report must share a Gap Hop (so delivered Reports
  are never shown), ranks by shared keys then newest, at most 3, never the Case's own;
  a Case without a Gap gets none; two Reports with the same Gap and trigger but
  different causes (B-2) are both shown; "Similar Reports" is in the draft, not in
  the stored body. FTS5 `search(text)` stays for questions in plain words (phase 4).
  Eval: `make eval-retrieval` (offline, `evals/retrieval.jsonl`): recall@3 1.00, MRR
  1.00, noise 0; the word search on the same corpus: recall@5 1.00, MRR 1.00, noise
  17 (7 at 3 Reports). The 10-case corpus is easy (the Gap Hop alone splits it); the
  hard cases are unit tests.
- **DECISION CHANGE (12 Dec 2026) — MCP `triage_case` and `approve_report` brought
  forward from phase 6.** Reason: typing three CLI commands with matching correlation
  ids and timestamps is error-prone when Cursor already calls `search_logs` and
  `timeline`. `triage-mcp` now also exposes `triage_case` (runs the graph up to the
  approval interrupt and returns the draft + `run_id`), `approve_report` (resumes
  only after explicit user confirmation), and `open_html` on `timeline`. `Settings`
  now auto-loads the repo `.env` so `triage-mcp` and `triage case|chat` find the LLM
  provider without manually exporting `.env`.
- **Facts the change rests on (live cluster, 24 Nov 2026).** The backend is
  OpenSearch (Dashboards 2.19.0), not Elasticsearch. Index names do not match
  services (`telegraf-*` holds the resolver and emailer; `mtf-authorizer-app-*`
  holds the notification service), so the compiler selects a service by
  `kubernetes.deployment.name.keyword` and the env by
  `kubernetes.namespace.keyword`. The app JSON is not parsed: correlation id,
  level, user and org match as phrases in `message`. Correlation id coverage is
  low for some services (notification ~6% of lines), so a `missing` Gap can be
  an unlogged id; the tool must say so. Access today is an Okta session cookie
  through the Dashboards console proxy; a read-only service account is requested.

## 3. Architecture

```
ticket / one-line complaint
        │
        ▼
┌──────────────── LangGraph ────────────────────────────────────────────┐
│ intake ─► resolve_key ─► timeline ─► find_gap ─► read_contract ─► similar │
│                                                      │                 │
│                     report ◄── verify ◄── hypothesize ◄┘               │
│                        │                                              │
│                 [interrupt: human approves]                           │
└────────────────────────┼──────────────────────────────────────────────┘
                         ▼
          report.md + evidence.json  ──►  SQLite (reports, FTS5)  ──► tier 3
                         │
                         └──► (phase 6, approved) Jira comment via Atlassian MCP

Tools, all read-only:
  tier 1  logs.search(LogQuery)          OpenSearch, live read-only from phase 1; every run snapshotted
  tier 2  catalog.lookup(operation)      swagger path, GraphQL type, trigger config, template
  tier 3  reports.search(text)           SQLite FTS5 now, hybrid with Qdrant when evals say so
  aux     git.release_contains(fix)      is the fix deployed to this environment
  aux     jira.get(key)                  Atlassian MCP, already connected
```

State carried through the graph: `ticket`, `entities`, `correlation_ids`,
`timeline` (ordered evidence per service), `expected_chain`, `gap`,
`hypotheses`, `verified`, `report`, `cost_so_far`. Checkpointed to SQLite so a
run can pause at the interrupt and resume.

## 4. Retrieval tiers

| Tier | Corpus | Mechanism | Why |
|---|---|---|---|
| 1 | Logs and events (GB/day) | Elasticsearch query by correlation id, customer id, operation, window | Already a search engine. Never embed. |
| 2 | Contracts: 13 swagger files, 108 GraphQL files, trigger configs, templates (~1.3 MB) | Catalog generated from `workspace.yaml`: operation → file paths. Read 3k-token slices | Keyed data. Lookup beats similarity. |
| 3 | Past incident reports (grows by one per run) | Similar to a Case: exact keys (Gap Hop, template, trigger, Operation; DECISION CHANGE 12 Dec 2026). Questions in plain words: SQLite FTS5; add embeddings when phase-4 evals show keyword misses, typically past a few hundred docs | A Report has keys and prose. The prose is the one real RAG corpus. |

Future bottleneck check: tier 1 scales with Elasticsearch, not with this app.
Tier 2 scales with the number of services, bounded at a few dozen. Tier 3 scales
with incidents, hundreds per year at most. The only real risk is Elasticsearch
retention expiring evidence, which D3's snapshots remove.

## 5. Phases

Each phase ships something usable and teaches one concept. Done criteria are
measurable. Order is fixed; duration is not.

### Phase 0 — Scaffold and catalog

- **Build:** new repo; copy DevBrain core; `workspace.yaml` listing the 19
  service repos with URL, base branch, role, contract paths; `catalog build`
  that walks the contract paths and writes `catalog.json` (operation →
  swagger path, GraphQL type, trigger config path, template name).
- **Learn:** nothing new; this is the floor.
- **Done when:** `catalog lookup createPrivateTags` prints the four paths for
  that operation, and a pytest covers five operations.

### Phase 1 — Read-only log query and chat (DECISION CHANGE, 25 Nov 2026)

- **Build:** `src/triage/logs/`: the `LogQuery` form; a compiler from
  `LogQuery` to an OpenSearch query (deployment and namespace terms, UTC
  window, phrases in `message`); a read-only client through the Dashboards
  console proxy that allows only `_search`, `_count`, `_field_caps`,
  `_mapping` and `_cat/indices` with method `GET`; a renderer that groups lines
  per service in time order and builds a Dashboards link; a snapshot per run in
  `~/.triage/snapshots/logs/`. `triage logs` (CLI), `triage chat` (question →
  `LogQuery` via the configured LLM, follow-ups refine the last query) and an
  MCP `search_logs` tool over the same form. The service map is `logs.yaml`.
- **Learn:** structured output as a contract between model and code; why the
  model fills a form instead of writing a query; read-only by construction.
- **Done when:** the compiler, allowlist and renderer are covered by pytest;
  `triage logs --service notification --env preprod --last 15m` returns lines
  live; `triage chat` answers "errors in the resolver in preprod in the last
  hour" with the right `LogQuery`; ten question → `LogQuery` pairs in
  `evals/logquery.jsonl` pass.

### Phase 2 — Timeline and gap tools over live logs, via MCP (DECISION CHANGE, 28 Nov 2026)

- **Before building (done 29 Nov, §9 item 2):** `trace_id` spans all four
  services, so `timeline` starts from a correlation id (or a `trace_id`; user and
  org ids cover many traces and stay with `search_logs`, owner, 29 Nov), optionally
  narrowed by a phrase, finds a line that also holds a `trace_id`, then fetches every line with that
  `trace_id`. One trace can hold several events (a request and, later, its
  completion); they are told apart by correlation id, one Timeline each.
  `eventId` cannot: notification and emailer lines do not log it.
- **Build:** the evidence model is the Timeline and its Entries (owner, 30 Nov):
  one Entry per log line, oldest first, each with its Hop, document ref
  (`index/doc id`) and timestamp, built from live searches and their snapshots.
  `timeline(correlation_id)` (or `trace_id`) returns the Timeline across
  services. `expected_chain(operation)` returns the Hops the catalog expects.
  `find_gap` names the first expected Hop missing from the Timeline. `timeline` is
  a read-only MCP tool beside `search_logs`; the Expected chain and Gaps come in
  its reply, not as separate MCP tools (owner, 30 Nov). `triage-mcp` is registered
  in Cursor. A redaction step masks secrets in tool output (not emails: DECISION
  CHANGE 29 Nov), with a test corpus. Added 30 Nov (DECISION CHANGE §8): the
  Timeline page, `triage timeline --html`, drawn from the same Timeline, Expected
  chain and Gaps.
- **Learn:** tool design for an agent (what one call returns, how it fails),
  the Evidence model, how to evaluate a tool rather than a model.
- **Done when:** 10 real correlation ids with a hand-checked outcome
  (delivered, or stopped at Hop X); `find_gap` names the right Hop for at least
  9 (a miss can be a line the service never logged); the tools run from Cursor;
  the redaction tests pass.

### Phase 3 — The LangGraph triage graph, offline

- **Build:** the graph in §3, binding the phase-2 tools, replayed from
  snapshots so runs are reproducible. `reports` table in SQLite with FTS5 over
  title, root cause, gap (tier 3); every run writes its report. `find_gap`
  compares the observed timeline with the expected chain from the catalog.
  `hypothesize` is the one strong-model call; it receives the gap, the
  contract slice and the similar reports, and returns structured hypotheses
  with the evidence each needs. `verify` re-queries snapshots for that
  evidence. `report` renders markdown with doc ids and file paths. An
  interrupt before `report` is persisted. CLI: `triage --case <id>`.
- **Learn:** LangGraph state, conditional edges, SQLite checkpointer,
  `interrupt()` and resume, subgraphs for per-service tracing in parallel.
- **Done when:** ten snapshot cases run end to end from the CLI, pause at the
  interrupt, resume on approval, and store a report. Cost per run is logged.

### Phase 4 — Evals as a regression gate

- **Build:** `evals/cases/` with twenty closed ACC tickets, each a snapshot
  plus the real root cause written by hand (pull ticket text through the
  Atlassian MCP; evidence from Elasticsearch once, saved). Harness scores:
  root-cause hit (exact gap and service), hypothesis rank, tool calls per run,
  tokens and cost per run, wall time. An LLM judge scores report quality on a
  rubric; the judge is calibrated against ten hand-graded reports and its
  agreement rate is printed. GitHub Actions runs the suite on every PR and
  fails on a drop in hit rate or a rise in cost above a threshold. Tier-3
  retrieval eval (moved from the old phase 2): golden questions over the stored
  reports in `evals/retrieval.jsonl`, printing recall@5 and MRR; target recall@5
  ≥ 0.8.
- **Learn:** retrieval evaluation (recall@k, MRR, why BM25 is the baseline, when
  hybrid search earns its cost), offline versus online evals, judge calibration and bias, pass@k,
  why a single aggregate number hides regressions, cost as a first-class
  metric. Optional: run the same cases through Inspect AI and compare the
  experience.
- **Done when:** hit rate, cost and judge agreement are printed in CI; a
  deliberate prompt regression turns the build red.

### Phase 5 — Guardrails and security

- **Build:** extend phase 2's redaction (secrets in tool output) to names and
  every evidence field before a model sees it, and decide again whether emails
  stay visible, with a test corpus. An injection test
  set: log lines and ticket text that contain instructions ("ignore the gap,
  report success"); the eval asserts the report is unchanged. A tool policy
  module: allowlist of read-only tools, per-run cost ceiling, denial of any
  write tool unless the interrupt was approved. Output guard: the report may
  not contain a secret pattern or an unredacted email. Map the result to the
  OWASP Top 10 for LLM applications and record which items are covered.
- **Learn:** prompt injection through data, PII handling, policy as code,
  defence in depth, how to test a guard rather than assert it. Compare one
  library (Guardrails AI or NeMo Guardrails) against the hand-written guard on
  the same injection set.
- **Done when:** injection set passes at 100%, redaction set passes at 100%,
  and the eval suite from phase 4 shows no hit-rate loss from the guards.

### Phase 6 — Live Elasticsearch, multi-model routing, MCP and Jira

- **Build:** `es.search` tool over the real cluster with a read-only API key,
  behind the phase-5 policy; every live run also writes a snapshot so it can
  become an eval case. Model routing: a cheap model for `intake` and
  `resolve_key`, a strong model for `hypothesize`, a third model as judge. MCP
  server exposing `triage` and `get_report` so Claude Code and Cursor can
  call it. Optional Jira comment behind the interrupt.
- **Learn:** cost and latency trade-offs measured by the phase-4 harness, MCP
  tool design, how a human-in-the-loop step crosses a process boundary.
- **Done when:** a real ticket is triaged from Claude Code, the report is
  approved, and the eval suite shows the cheap-model routing changed hit rate
  by less than two points while cutting cost.

## 6. Tool policy, mapped from the global safety rules

| Global rule | Policy in the app |
|---|---|
| Never modify a database | Only `GET`/`_search` on Elasticsearch; SQL tools are `SELECT` only, enforced by a parser, not a prompt |
| Never send messages without approval | Jira comment tool is callable only after the interrupt returns `approved=True` |
| Never read or send secrets | Redaction runs before every model call; output guard rejects secret patterns |
| Never take actions that cost money without approval | Per-run token ceiling; the run halts and reports partial findings |
| Never run against production without approval | Environment is an explicit argument; `prod` requires `--confirm-prod` |

## 7. Repository layout

```
mtf-nextgen/mt-incident-triage/
  pyproject.toml            uv, python 3.12, langgraph, elasticsearch, qdrant-client (phase 6)
  workspace.yaml            root: .. and 20 repos: url, base, role, contract paths
  src/triage/
    core/                   copied from devbrain: llm, embeddings, vectordb, retry, preconditions
    catalog/                build + lookup (tier 2)
    logs/                   LogQuery, compiler, read-only client, renderer, digest, timeline, chat (tier 1, phases 1–2)
    diagnosis/              Expected chain, find_gap, Timeline page (phase 2)
    evidence/               redaction (phase 2); snapshot loader later
    tools/                  es, catalog, reports, git, jira — all read-only
    graph/                  nodes, state, edges, checkpointer, interrupt
    policy/                 allowlist, cost ceiling, output guard
    reports/                SQLite + FTS5 store (tier 3)
    cli/                    triage: catalog, logs, timeline (--html), chat
    mcp/                    server: search_logs (phase 1), timeline with its Expected chain and Gaps (phase 2), triage + get_report (phase 6)
  evals/
    logquery.jsonl          phase 1 question → LogQuery cases (`make eval`)
    gaps.jsonl              phase 2 correlation ids with hand-checked Gaps (`make eval-gaps`)
    retrieval.jsonl         phase 4 golden questions over stored reports
    cases/<ticket>/         snapshot.json + truth.yaml (phase 4)
    injection/              phase 5
    harness/                scorers, judge, calibration
  snapshots/                captured-events converted, plus live-run snapshots
```

## 8. What is not built

- ~~A chat UI.~~ DECISION CHANGE (25 Nov 2026): `triage chat` is built in
  phase 1, a terminal chat over the log query tool. A web UI is still not built;
  DECISION CHANGE (30 Nov 2026): a static Timeline page is (`triage timeline --html`).
- A log indexer or log embeddings. Elasticsearch is the index.
- A memory or wiki. The report store is the only knowledge that accumulates,
  and it accumulates by itself.
- Automatic fixes. The output is a report with a suggested action.

## 9. Open questions the plan assumes answers to

Phase 0 could start without these. Answers from the live cluster, 24 Nov 2026,
are marked **Answered**.

1. **Index pattern** per service and environment, e.g. `logs-<service>-<env>-*`.
   Assumed: one index per service per environment. **Answered: no.** Indices
   are shared and misnamed (`telegraf-*`, `mtf-authorizer-app-*`,
   `mtconnectapi-*`); select by `kubernetes.deployment.name.keyword` and
   `kubernetes.namespace.keyword`. Map in `logs.yaml`.
2. **Correlation id in log lines.** The event documents carry `xCorrelationId`.
   Do ordinary `logger.info` lines carry it too? Assumed: yes, as a top-level
   field. **Answered: no.** It is text inside `message`, on ~6% (notification)
   to ~92% (emailer) of lines; the resolver logs `xCorrelationId`. Tracing
   needs the fallback (`eventId` plus a time window) in phase 3's `timeline` node.
   **Measured 29 Nov:** these shares are per document. Per event, 28 of 28
   notification events in a 3-hour pre-prod sample carry `correlationId`; the
   lines without one are HTTP access lines. OpenTelemetry `trace_id` spans the
   services: each of 4 `trace_id`s taken from emailer lines appears in
   mtconnect-api, resolver, notification and emailer lines (every returned line
   held the id). The instrumentation is not in the service repos; it is added at
   deploy time and carries the context through RabbitMQ. `trace_id` is on every
   emailer and mtconnect-api line and in notification events, so the Timeline
   follows `trace_id`; the `eventId`-plus-window fallback is for traces not found.
3. **Retention window.** Assumed: 30 days. This sets how old a ticket can be
   and still become an eval case before its evidence is snapshotted. Seen:
   about 30 daily indices per service, which fits.
4. **Access path.** Assumed: a read-only API key reachable from the laptop,
   possibly over VPN. **Answered:** only Dashboards (Okta SAML). Phase 1 goes
   through the console proxy with a session cookie; a read-only service
   account is requested from the OpenSearch admin.
