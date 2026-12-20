# ADR-0005: Probe keys, the daily probe spend cap and the probe schedule

Date: 2026-12-16

Issues: #37, #45 (a probe every 15 minutes)

## Context

Spec #1 says probes use their own low-privilege key, call a cheap model, run
at a low frequency with jitter, and stop when a daily spend cap is reached.
The first version sent each provider's admin key, asked OpenAI for a Claude
model, and probed on every 15-minute cycle. It guessed the provider from the
base URL. The simulator had no message endpoint, so every probe stored a
404.

The spec names no cap, no frequency, and no way to price a probe. Nothing
loaded prices into `price_table` outside the tests. Availability counted every
`probe_result` outcome other than `ok` as down, until ADR-0014.

## Decision

1. **A separate key and model per provider.** `ANTHROPIC_PROBE_KEY` and
   `OPENAI_PROBE_KEY` authenticate probes. `ANTHROPIC_PROBE_MODEL`
   (default `claude-haiku-5-5`) and `OPENAI_PROBE_MODEL` (default
   `gpt-4o-mini`) name the model. The caller names the provider; the runner
   never reads it from the URL. `probe` exits with an error, before it sends
   anything, when a provider's probe key is the same as its admin key.
2. **Price probes from `price_table`.** `monitor seed-prices` loads the
   researched prices, and `make migrate` runs it. Today's probe spend is the
   input and output tokens in `probe_result` since UTC midnight, priced at
   the uncached input and output rates in effect that day.
3. **Cap probe spend at $0.50 a day.** Before each probe, `probe` checks
   today's spend against `PROBE_DAILY_CAP_USD`. At or above the cap it sends
   nothing and writes a `probe_skip` row with the spend and the cap. A probe
   model with no price is skipped with reason `unpriced`, because its spend
   cannot be bounded.
4. **Record skips in their own table.** A skip is not a probe result, so it
   does not go in `probe_result`, which holds only probes that were sent.
5. **Probe each provider every 15 minutes, with jitter.** `probe` sends a
   provider's probe once its last stored probe is `PROBE_INTERVAL_MINUTES`
   (default 15) old, less 5 minutes. Without the 5 minutes, a probe delayed by
   jitter would make the next cycle skip. The default was one probe an hour
   until #45: the 1-hour window then held one or two results, too few to
   measure an error rate. `probe` waits a random 0 to
   `PROBE_JITTER_SECONDS` (default 30) before each probe it sends. A probe
   that is not due is not recorded.

## Consequences

- A leaked probe key can send messages but cannot read usage, cost or the
  key inventory.
- In the simulator a probe sends 11 input tokens and gets 1 output token
  back, about $0.000002 at the default models. A probe every 15 minutes per provider
  spends about $0.0004 a day, so the cap stops runaway probing, not normal
  probing.
- The cap counts probes from both providers together. When it trips, both
  providers stop until UTC midnight.
- An empty `price_table` skips every probe as `unpriced`. A deploy that does
  not run `make migrate` takes no probes until it does.
- A 1-hour window holds about four results per provider when cycles run on
  time. One failed probe still moves it by 25 points, so the burn alert needs
  two failures (ADR-0014).
- A cycle that starts less than 10 minutes after the last probe sends none.
  This happens when GitHub starts one cycle late and the next on time.
- The monitor self-check alert (#42) can read `probe_skip` to report that
  probes have stopped.
