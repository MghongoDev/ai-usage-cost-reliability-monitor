# ADR-0006: The per-key usage anomaly score

Date: 2026-12-17

Issue: #40

## Context

Spec #1 asks for a `robust_z` rule: a median and MAD score, on completed
hourly buckets only, against the same hour of week, with a minimum-volume
floor. Ticket #40 adds that the score is per key, the floor counts tokens,
the baseline leaves out the scored bucket, and the fingerprint is rule plus
key.

The spec names no baseline length, threshold or floor. It does not say what
to do when every baseline week is the same, which makes the MAD zero and the
score a division by zero. The free Postgres deletes data after 30 days
(ADR-0001). Anthropic usage rows carry no request count, and console usage
has no key. Both providers store no row for an hour with no usage; in the
simulator a key has usage in about a quarter of its hours.

## Decision

1. **Score the last completed hour only.** Each evaluation scores the hourly
   bucket that ended at or before the evaluation time. The hour still filling
   is never scored. Earlier hours are not scored again.
2. **Score each key by its tokens.** A key's volume is its input, cached
   input, cache creation and output tokens in the hour, summed over models
   and scopes. Usage with no key is not scored. A key used in more than one
   scope is reported with the first scope id in sort order.
3. **Baseline the same hour in the previous four weeks.** Each of those
   hours is a point: the key's tokens, or 0 when the hour has no row. An
   hour before the key's first hourly row is not a point. A daily row does
   not count, because it starts at 00:00, before the key was used. With fewer
   than three points the key is not scored.
4. **Floor the MAD.** The MAD is at least 5% of the baseline median, and at
   least one token. The score is `0.6745 * (tokens - median) / MAD`.
5. **Alert on upward spikes only.** A key is a finding when its hour has at
   least `min_tokens` (default 1,000) tokens and scores at least `threshold`
   (default 3.5). The subject is provider plus key.

## Consequences

- One past spike in the baseline barely moves the median or the MAD, so it
  does not hide the next spike. A mean and standard deviation would.
- A spike fires within about 30 minutes of its hour ending: the hour must
  complete, and the rule fires after two evaluations.
- A spike over several hours is one alert, because each hour's finding has
  the same fingerprint. The alert resolves after four clear evaluations.
- A key is not scored until its first row is at least three weeks old. A
  leaked new key needs another rule, such as the new key rule in #41.
- A usually idle key that starts a runaway loop has a baseline of zeros, so
  any hour over `min_tokens` alerts.
- The same holds for a key used at irregular hours: its baseline is mostly
  zeros, so `min_tokens` is the only guard against noise. Over 7 days of
  simulator data, 187 of 287 key-hours with usage would alert with no floor,
  and none with the 1,000-token default, because no simulated key passes 923
  tokens in an hour. Raise `min_tokens` if real keys alert on normal use.
- An hour the collector failed to fetch also has no row, so it counts as 0
  tokens and can make a later hour look like a spike. Failed runs are in
  `collector_run`, and the collector staleness alert (#42) covers outages.
- Without the MAD floor, a key at a steady 1,000 tokens an hour that jumps to
  50,000 would never alert. With it, a key whose baseline never varies needs
  a rise of about 26% over its median to score 3.5.
- A drop in usage never alerts. A key that stops being used is the unused
  key rule's job (#41).
- Four weeks is the longest baseline the 30-day database keeps.
