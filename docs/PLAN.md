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

## 3. Architecture

```
ticket / one-line complaint
        │
        ▼
┌──────────────── LangGraph ────────────────────────────────────────────┐
│ intake ─► resolve_key ─► trace ─► find_gap ─► read_contract ─► similar │
│                                                      │                 │
│                     report ◄── verify ◄── hypothesize ◄┘               │
│                        │                                              │
│                 [interrupt: human approves]                           │
└────────────────────────┼──────────────────────────────────────────────┘
                         ▼
          report.md + evidence.json  ──►  SQLite (reports, FTS5)  ──► tier 3
                         │
                         └──► (phase 5, approved) Jira comment via Atlassian MCP

Tools, all read-only:
  tier 1  es.search(index, filters)      Elasticsearch, phase 5 live; before that, snapshots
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
| 3 | Past incident reports (grows by one per run) | SQLite FTS5; add embeddings when phase-3 evals show keyword misses, typically past a few hundred docs | Prose with no keys. The one real RAG corpus. |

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

### Phase 1 — Evidence snapshots and tier-3 search, with the first eval set

- **Build:** `Evidence` model (ordered timeline, one entry per service hop,
  each with index, doc id, timestamp, fields kept). Snapshot loader that turns
  the 94 files in `captured-events/` into timelines. `reports` table in SQLite
  with FTS5 over title, root cause, gap. Thirty golden questions with known
  answers over the catalog and reports, in `evals/retrieval.jsonl`.
- **Learn:** retrieval evaluation. Recall@k and MRR. Chunk by section versus
  by file. Why BM25 is the right baseline. When hybrid search earns its cost.
- **Done when:** retrieval eval runs in pytest and prints recall@5 for tier 2
  and tier 3. Target: tier 2 recall@1 = 1.0 (it is a lookup); tier 3 recall@5
  ≥ 0.8 on the golden set.

### Phase 2 — The LangGraph triage graph, offline

- **Build:** the graph in §3 with tools bound to snapshots only. `find_gap`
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

### Phase 3 — Evals as a regression gate

- **Build:** `evals/cases/` with twenty closed ACC tickets, each a snapshot
  plus the real root cause written by hand (pull ticket text through the
  Atlassian MCP; evidence from Elasticsearch once, saved). Harness scores:
  root-cause hit (exact gap and service), hypothesis rank, tool calls per run,
  tokens and cost per run, wall time. An LLM judge scores report quality on a
  rubric; the judge is calibrated against ten hand-graded reports and its
  agreement rate is printed. GitHub Actions runs the suite on every PR and
  fails on a drop in hit rate or a rise in cost above a threshold.
- **Learn:** offline versus online evals, judge calibration and bias, pass@k,
  why a single aggregate number hides regressions, cost as a first-class
  metric. Optional: run the same cases through Inspect AI and compare the
  experience.
- **Done when:** hit rate, cost and judge agreement are printed in CI; a
  deliberate prompt regression turns the build red.

### Phase 4 — Guardrails and security

- **Build:** a redaction step that strips emails, names and tokens from every
  evidence field before a model sees it, with a test corpus. An injection test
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
  and the eval suite from phase 3 shows no hit-rate loss from the guards.

### Phase 5 — Live Elasticsearch, multi-model routing, MCP and Jira

- **Build:** `es.search` tool over the real cluster with a read-only API key,
  behind the phase-4 policy; every live run also writes a snapshot so it can
  become an eval case. Model routing: a cheap model for `intake` and
  `resolve_key`, a strong model for `hypothesize`, a third model as judge. MCP
  server exposing `triage` and `get_report` so Claude Code and Cursor can
  call it. Optional Jira comment behind the interrupt.
- **Learn:** cost and latency trade-offs measured by the phase-3 harness, MCP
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
  pyproject.toml            uv, python 3.12, langgraph, elasticsearch, qdrant-client (phase 5)
  workspace.yaml            root: .. and 20 repos: url, base, role, contract paths
  src/triage/
    core/                   copied from devbrain: llm, embeddings, vectordb, retry, preconditions
    catalog/                build + lookup (tier 2)
    evidence/               models, snapshot loader, redaction
    tools/                  es, catalog, reports, git, jira — all read-only
    graph/                  nodes, state, edges, checkpointer, interrupt
    policy/                 allowlist, cost ceiling, output guard
    reports/                SQLite + FTS5 store (tier 3)
    cli/                    triage, catalog, evals
    mcp/                    server (phase 5)
  evals/
    retrieval.jsonl         phase 1 golden questions
    cases/<ticket>/         snapshot.json + truth.yaml (phase 3)
    injection/              phase 4
    harness/                scorers, judge, calibration
  snapshots/                captured-events converted, plus live-run snapshots
```

## 8. What is not built

- A chat UI. Claude Desktop and Claude Code are the UI, via MCP.
- A log indexer or log embeddings. Elasticsearch is the index.
- A memory or wiki. The report store is the only knowledge that accumulates,
  and it accumulates by itself.
- Automatic fixes. The output is a report with a suggested action.

## 9. Open questions the plan assumes answers to

Phase 0 can start without these; phase 5 cannot.

1. **Index pattern** per service and environment, e.g. `logs-<service>-<env>-*`.
   Assumed: one index per service per environment.
2. **Correlation id in log lines.** The event documents carry `xCorrelationId`.
   Do ordinary `logger.info` lines carry it too? Assumed: yes, as a top-level
   field. If not, tracing falls back to `eventId` plus a time window, and
   phase 2's `trace` node needs a second strategy.
3. **Retention window.** Assumed: 30 days. This sets how old a ticket can be
   and still become an eval case before its evidence is snapshotted.
4. **Access path.** Assumed: a read-only API key reachable from the laptop,
   possibly over VPN. If only Kibana is available, phase 5 needs a proxy
   decision.
