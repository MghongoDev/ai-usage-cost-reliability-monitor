# ADR-0004: Collector request limits, retries and raw payload retention

Date: 2026-12-16

Issue: #36

## Context

Spec #1 says the collectors retry with backoff and jitter on 429 and 5xx,
honor Retry-After, and respect each provider's bucket limit for every width.
It also says raw payloads are stored with a retention policy. The first
version retried every HTTP error, including 400, 401 and 404, ignored
Retry-After, and never split a window. The simulators always answered in a
single page, so the collectors' page loops never ran. Nothing deleted old
raw payloads.

The spec names no retention period, no limit on how long to wait for a
Retry-After, and no page size for the collectors to request. Anthropic allows
100 Admin API requests a minute for each organization, and both APIs snap a
request's start time to the start of its bucket.

## Decision

1. **Retry 429 and 5xx only, as the spec says.** The admin client retries
   them up to five attempts in all. Any other 4xx, and any network error,
   fails at once.
2. **Never retry sooner than Retry-After asks.** When the response sends a
   Retry-After of 60 seconds or less, the client waits that long. When it
   asks for more, the request fails at once instead of waiting. Without a
   Retry-After, the client waits 1, 2, 4 and 8 seconds, each plus up to one
   second of random jitter.
3. **Split windows, then ask for the largest page.** The collectors split a
   window longer than the width allows into chunks of at most the maximum
   bucket count (1m: 1440, 1h: 168, 1d: 31; OpenAI costs: 180). The first
   chunk starts at the bucket boundary at or before the window's start, so
   no chunk touches one bucket more than the limit. Each request
   asks for that maximum as its `limit`, so a chunk normally takes one
   request. The collectors still follow `has_more` and `next_page` to the
   end.
4. **Keep raw payloads for 14 days.** `monitor prune-raw` deletes older
   payloads and runs at the end of every cycle. The period is the
   `RAW_PAYLOAD_RETENTION_DAYS` setting.
5. **Keep every page and count unknown fields.** A collection stores each
   page it fetches in `raw_payload`. It stores the count of unknown response
   fields on `collector_run.unknown_fields` and logs a warning when the count
   is above zero.

## Consequences

- A bad request or a revoked key fails the run in one request instead of
  five, and does not spend the rate limit on retries that cannot succeed.
- One request spends at most four minutes waiting between its five
  attempts. If the provider needs a longer wait, the run fails and the next
  cycle, 15 minutes later, re-pulls the window.
- A dropped connection or a timeout fails the run; the client does not
  retry it. The next cycle fetches the same trailing window, so the cost is
  one cycle's delay.
- Flooring the start means a run can fetch up to one bucket before the
  window it was asked for. The upsert is idempotent, so the extra bucket
  does no harm.
- At the default page sizes, a seven-day backfill at 1m would take 168
  requests, more than Anthropic allows in a minute. With the largest page it
  takes seven.
- Fourteen days of raw payloads cover two weeks of drift investigation and
  stay small on the free Postgres, which expires after 30 days anyway
  (ADR-0001). An investigation that needs older payloads has to copy them
  out first.
- Storing every page writes more rows than storing the last page only, and
  the retention period bounds that growth.
