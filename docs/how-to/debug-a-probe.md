# Debug a probe

A probe failure is stored, not raised. This guide shows how to read what a
probe reported and decide what to do about it.

## What a probe records

`monitor probe` sends one canary request to each provider that is due one,
using its probe key, and stores the outcome in `probe_result`. The control plane reads it back:

```bash
curl http://127.0.0.1:8001/probes?limit=5
```

Each row carries:

| Column | Meaning |
| --- | --- |
| provider | anthropic or openai |
| probed_at | when the probe ran (RFC 3339) |
| outcome | ok, rate_limited, server_error, overloaded, timeout, auth_error, bad_request, network |
| latency_ms | the measured latency |
| status_code | the HTTP status returned |
| model | the model probed |
| input_tokens / output_tokens | tokens returned by the model |
| attempt_count | how many attempts were made |

The Reliability dashboard shows availability, latency and the error mix over
time. `server_error`, `overloaded`, `timeout` and `network` count as the
provider being down. The other failures are on our side and do not lower its
availability (ADR-0014).

## Common outcomes

**ok, low latency.** The provider answered promptly. Nothing to do.

**auth_error, status_code 401 or 403.** The probe key was rejected. With the
simulator any non-empty key passes; with a real key check that
`ANTHROPIC_PROBE_KEY` or `OPENAI_PROBE_KEY` is set and unexpired, and that it
may call the message API.

**bad_request, status_code 404.** The provider does not serve the model.
Check `ANTHROPIC_PROBE_MODEL` or `OPENAI_PROBE_MODEL`.

**bad_request, another status.** The provider rejected the request. Check the
base URL, the model, and the endpoint. A probe against a real provider
needs the correct path (`/v1/messages` for Anthropic, `/v1/chat/completions`
for OpenAI).

**timeout.** The request did not return before the timeout. Check the base
URL for a typo, and check for network or load-balancer issues between the
simulator and the collector.

## When no probe row appears

If `probe` exits with `ANTHROPIC_PROBE_KEY is the admin key` (or the OpenAI
equivalent), it sent nothing. Set a key that can only call the message API.

`probe` prints why it sent nothing:

- `not due`: the provider was probed less than 10 minutes ago, which is
  `PROBE_INTERVAL_MINUTES` less 5 minutes. Wait for the next cycle.
- `skipped (spend_cap ...)`: today's probe spend reached
  `PROBE_DAILY_CAP_USD`. Probes start again after UTC midnight. Read
  `probe_skip` for the spend and the cap, and check `probe_result` for
  probes with unusually high token counts.
- `skipped (unpriced ...)`: `price_table` has no input or output price for
  the probe model. Run `make migrate`, which loads the prices, or pick a
  priced model.

## What to do

1. Confirm the simulator is up: `curl http://127.0.0.1:8001/health`.
2. Read the probe rows and look at `outcome`, `status_code`, and
   `attempt_count`.
3. If the base URL points at the wrong service, fix `.env` and restart the
   collector.
4. Wait for the next cycle and re-read `/probes` to confirm the outcome
   clears.

## Related

- The control-plane reference documents the `/probes` and `/health`
  endpoints.
- The security posture explains how admin keys are handled.
- ADR-0005 explains the probe key, the spend cap and the probe schedule.
