# Incident triage

First-pass diagnosis of "a customer did not get notification Y" on the mtf-nextgen
notification platform: where along the pipeline the notification stopped, and why.

## Language

### The pipeline

**Operation**:
The user action that starts a notification, named by its GraphQL mutation (`source.operation`), e.g. `createPrivateTags`.
_Avoid_: event type, action

**Expected chain**:
The Hops an Operation's notification should pass through, derived from the contracts: a trunk (raw event, enricher, trigger row) that splits, after the trigger, into one branch per channel the trigger row enables (email, in-app).
_Avoid_: flow definition, contract path

**Hop**:
One pipeline stage observing a single event, named as the flow validator names it: `RAW_PUBLISHED`, `ENRICHED`, `DISPATCH_INBOUND`, `NOTIFICATION_CREATED`, `BEACON_SENT`, `EMAIL_PUBLISHED`, `DLQ`; plus `EMAIL_SENT`, the email service accepting the email, which the validator does not observe.
_Avoid_: step, service hop, span

**Timeline**:
The observed Hops for one correlation id, in time order.
_Avoid_: trace, event flow, evidence (when meaning the whole sequence)

### The evidence

**Log query**:
A typed request for log lines: environment, services, time window, ids, level and words to match. The model fills it in; it never writes the search itself.
_Avoid_: search query, filter, DSL

**Split event**:
One log event that a service printed over many lines and the log store keeps as separate documents; it is rebuilt into one event before anyone reads it.
_Avoid_: multi-line log, fragment

**Problem**:
One kind of log line in an answer: the same service, headline and detail once ids and numbers are ignored, with how often and when it occurred.
_Avoid_: error group, cluster, issue (an issue is a Jira ticket)

**Snapshot**:
The saved record of one search: the log query, the request sent and the lines returned, so the search can be replayed without the live cluster.
_Avoid_: capture, dump, evidence file

### The diagnosis

**Gap**:
The first Hop in the Expected chain after the furthest one the Timeline shows, or a shown Hop that contradicts its contract. A later Hop proves the earlier ones happened, even when a trace starts mid-chain. Each channel branch that did not finish has its own Gap.
_Avoid_: failure point, break, missing hop

**Case**:
One complaint to triage, in plain words ("org 123 did not get the export-ready email yesterday"), with whatever ids and time window are known. One triage run works one Case.
_Avoid_: ticket (a ticket is in Jira), incident, request

**Case bundle**:
Everything one triage run read from the logs, saved together so the run can be replayed when the logs have expired.
_Avoid_: snapshot (a Snapshot is one search), recording, fixture

**Hypothesis**:
A proposed cause of a Case's Gap, with the evidence that would confirm it.
_Avoid_: guess, theory, root cause (until verified)

**Report**:
The approved result of one triage run: the Case, its Timeline, Gap, Hypotheses and what checking them found, citing log documents and contract files. Only an approved Report is kept.
_Avoid_: summary, write-up, ticket comment

**Gap kind**:
`missing` when the Hop never appears; `contradicts` when it appears with the wrong routing key, template, recipient or channel.
