# AI Usage Monitor

One system that reads the Anthropic and OpenAI admin APIs, stores normalized
usage and cost, probes both providers for availability and latency, and raises
alerts when spend, usage, or reliability looks wrong.

## Words to use

**Collector**
The component that reads one provider's admin API into normalized database
rows. It never writes to the provider.

**Probe**
A tiny live request to a provider's message API that measures availability and
latency. The admin APIs report neither, which is why probes exist.

**Probe key**
A low-privilege provider key that can call the message API but not the admin
API. Probes use it and never an admin key (ADR-0005).

**Probe spend cap**
The most a day's probes may cost, `PROBE_DAILY_CAP_USD`. Today's spend is the
tokens in `probe_result` since UTC midnight, priced from `price_table`. At the
cap, probes stop until midnight (ADR-0005).

**Probe skip**
A probe that `probe` did not send because the spend cap was reached or the
probe model has no price. It is stored in `probe_skip`, not `probe_result`,
because it is not an outage. A probe that is not due yet is not a skip.

**Scope**
The organizational unit a vendor groups usage by: an Anthropic workspace or an
OpenAI project.

**Key**
A provider API key tracked in the inventory, with an owner, a status, and a
last-used date. Do not call it a credential or a token.

**New entity**
A key or model first seen within the last 24 hours, judged against all stored
history. A key is seen at the earliest of its creation time, first inventory
fetch and first hourly usage row (ADR-0007).

**Sighting**
When the monitor first knows of a key: the earliest of the provider's
creation time, its first key inventory fetch and its first hourly usage row.
A model's sighting is its first hourly usage row. A provider is watched from
its first stored fetch or usage row (ADR-0007).

**Dormant key**
A key used again after at least 14 days with no usage. A key never used counts
as unused from when it was first seen (ADR-0007).

**Unused key**
An active key, first seen more than 14 days ago, with no usage in that time
(ADR-0007).

**Bucket**
One row of time-bucketed usage, fixed by a start time and a width of 1 minute,
1 hour, or 1 day.

**Completed bucket**
A bucket whose time has ended. The usage anomaly rule scores only the last
completed hourly bucket, never the hour still filling (ADR-0006).

**Baseline**
The values a bucket is compared with. For the usage anomaly rule, a key's
tokens in the same hour of the week in each of the previous `baseline_weeks`
weeks (default 4), with 0 for an hour that has no row. Hours before the key's
first hourly row are left out.
It never includes the bucket being scored (ADR-0006).

**Anomaly score**
How far a key's hourly tokens sit above its baseline, measured with the
median and the MAD (median absolute deviation) instead of the mean and the
standard deviation. The rule type that computes it is `robust_z`
(ADR-0006).

**Window**
The time range one collector run re-fetches. Every run re-pulls today
and the two whole UTC days before it.

**Window chunk**
One piece of a window that is longer than the provider allows in a single
request. The limit depends on the bucket width: 24 hours at 1m, 7 days at
1h, 31 days at 1d, 180 days for OpenAI costs. See ADR-0004.

**Page**
One response in a paginated series. While `has_more` is true, the response's
`next_page` token fetches the next page. Do not confuse it with a window
chunk: one chunk can take several pages.

**Raw payload**
A provider response body stored as fetched, one row per page, so schema
drift can be investigated later. `prune-raw` deletes them after the
retention period (14 days by default; ADR-0004).

**Collector run**
One fetch from one provider endpoint, recorded as a row in `collector_run`.
Its source names the provider and the kind of fetch: `anthropic.usage`,
`openai.cost`, and so on. A backfill records its runs as `backfill`. A failed
fetch keeps its row even though the cycle's data rolls back (ADR-0008).

**Unknown field**
A field in a provider response that the normalizer does not recognize. Usage
and cost responses are both checked, at every level of the response. Each
collector run stores the count of them and logs a warning, naming the
provider and endpoint, when it is above zero. A rising count means a
provider has changed the shape of its responses.

**Simulator**
The FastAPI service that mimics both providers' admin and message endpoints and
injects the scenarios. It is the system's data source whenever real admin keys
are absent. Do not call it a mock or a fake API.

**Scenario**
A labelled fault the simulator injects, written in `scenarios.yaml` with a
start, a duration, ground truth and one effect. Its window runs from the
start until start plus duration. A usage effect changes the usage buckets
that start inside the window; an outage changes the requests that arrive
inside it (ADR-0010). Do not call it a test case or a simulation.

**Clean baseline**
The data the simulator serves for a seed with no scenarios. Outside every
scenario window, the simulator's responses match it. Not the usage anomaly
rule's Baseline, which is a key's own history.

**Cycle**
One full pass of collect, probe, rule evaluation, and raw payload pruning. Locally a cycle runs
every 15 minutes under the scheduler; in the deployed instance a scheduled
workflow triggers it.

**Cycle time**
The time a command reads from its clock and uses for every row it writes and
every comparison it makes. It is the current time, except in a test or a
backtest, which sets it. `probe` reads its clock again for each probe
(ADR-0011). Not the time a cycle takes to run.

**Incident**
The window in generated data where a scenario is active. One scenario can
produce many incident windows across a backtest. Do not call it an outage or
an event.

**Backtest**
A run of the real cycle over simulated October 2026, every 15 minutes, to
measure which incidents the rules catch and how fast. Each incident and the 30
clean days get their own empty database. `backtest.yaml` sets it up and
`docs/alert-eval.md` holds the result (ADR-0016). Do not call it a replay.

**Detection delay**
The time from the start of an incident's window to the first fire notice that
names the incident's provider, and its key when the incident has one. An alert
about the whole provider, with no key, also counts. It is a multiple of the
15-minute cycle.

**False alert**
A fire notice during the backtest's clean days that `backtest.yaml` does not
list as expected. The expected ones are true of the simulator's data, such as
keys whose names break the naming pattern.

**Known miss**
An incident the backtest does not catch, listed in `backtest.yaml` with the
rule that would catch it. A miss with no such entry fails the backtest.

**Tuning seed**
The simulator seed that rule thresholds may be adjusted against. The backtest
table comes from a different seed, the report seed, which is never used for
tuning.

**Token class**
One billing category of tokens: uncached input, cached input, cache creation,
or output. Each carries its own price.

**Fingerprint**
The rule plus subject identity of an alert. Deduplication, cooldowns, and
resolve notices key off it. Do not call it an alert id or a hash.

**Backtest**
Running the rule engine over simulator data with known ground truth to measure
detection delay and false alerts. Do not call it a replay or a dry run.

**Estimated cost**
Usage priced from `price_table` at the rates in effect on the UTC day it
happened (ADR-0013). It exists for every key. Do not call it spend.

**Billed cost**
What a provider's cost report charges a scope for a day. It has no per-key
breakdown.

**Budget**
The most a scope may spend in a month, set in `budgets.yaml`. It applies until
a later entry for the scope replaces it (ADR-0013). Not the probe spend cap.

**Projected spend**
What a scope will be billed this month if it keeps spending at the rate of its
bills so far. The budget alert compares it with the budget (ADR-0013).

**Unpriced**
Usage of a model that lacked a price for at least one kind of token on the day
it happened (ADR-0013). Its estimated cost shows as unpriced, never as zero.

**Stale**
A collector source whose newest successful run is older than the staleness
rule's `max_age`, or that has never had one. The rule judges each source on its own, by
its exact name (ADR-0009). Stale data counts as unknown, never as zero usage.

**Self-check alert**
An alert about the monitor's own failures rather than a provider's: a stale
collector source, or the probe spend cap stopping probes (ADR-0009). Do not
confuse it with the heartbeat, which an outside service watches.

**Heartbeat**
An outbound ping sent on every healthy monitor cycle. An external service
alerts when the pings stop. Do not call it a watchdog.

**Reconciliation**
Comparing a scope's estimated cost for a day against its billed cost, reported
as a percentage of the bill. Do not call it an audit or a cross-check.

**Availability**
The share of probes a provider answered, out of those it answered or failed. A
probe that failed for a reason on our side, such as a rate limit or a rejected
key, does not count (ADR-0014).

**Unknown**
An hour with no probe result that shows whether the provider was up. Unknown
time is never counted as available.

**SLO**
The availability target for one provider: 99%, measured over a fast window of
1 hour and a slow window of 24 hours. Do not call it an uptime goal.

**Error budget**
The share of probes a provider may fail and still meet its SLO: 1%.

**Burn rate**
A provider's error rate divided by its error budget. At 1 it fails exactly what
the budget allows; at 14.4 it spends 2% of a 30-day budget in an hour
(ADR-0014).

**Runbook**
The document an alert links to, telling an operator what to check and what to
do. Do not call it a playbook.

**Control plane**
The HTTP API that serves collected data, probes, and metrics. It is a
separate process from the collectors. Grafana reads Postgres instead. Do not
call it the UI or an endpoint.

**Digest**
The Prometheus text emitted at GET /metrics. Do not call it a metrics page or
a summary.

**Alert state**
An alert is `pending` while its condition has held for fewer evaluations than
the rule's `for_evaluations`, `firing` once it has, and `resolved` after the
condition has been false for `resolve_after` evaluations. Do not call it
open/closed or active/inactive.

**Finding**
One subject for which a rule's condition holds in this evaluation. A rule
returns findings; the engine turns them into alert state. Do not call it a
result or a hit.

**Notice**
A message sent to a sink about one alert: a fire notice, a reminder, or a
resolve notice. Do not call it a notification event or a page.

**Episode**
One run of an alert from the first evaluation its condition holds to its
resolve. A resolved alert that fires again starts a new episode. Do not call
it an incident; that word belongs to the simulator's injected scenarios.

**Policy**
A rule's lifecycle settings in `rules.yaml`: `for_evaluations`,
`resolve_after`, `cooldown` and `reminder_interval`. Do not call it the rule
config or thresholds.

**Cooldown**
The minimum time between the last notice for a fingerprint and a new fire
notice for it, so a flapping condition does not notify twice. Do not call it
a snooze or a silence.

**Reminder**
A notice repeated at the rule's reminder interval while an alert stays
firing. Do not call it a re-alert or an escalation.

**Sink**
Where the monitor delivers notices: the console by default, Slack when a
webhook URL is set. Do not call it a channel or a notifier.

**Rule**
A named condition evaluated over recent state that can fire an alert. Do not
call it a check, a test, or a monitor.

**Dataset**
A named slice of a table served by the control plane (`usage`, `cost`,
`inventory`, `probes`, `slo`, `alerts`). Do not call it an endpoint or a
route.

**Runner**
The component that executes one probe and returns the raw outcome. Do not
call it a worker or a job.
