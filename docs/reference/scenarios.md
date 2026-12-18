# Scenarios reference

`scenarios.yaml` lists the incidents the simulator injects. `SCENARIOS_FILE`
names the file and `SEED` sets the simulator's random draws
([configuration reference](config.md)). ADR-0010 explains how the scenarios
apply.

## File format

```yaml
scenarios:
  - name: runaway_loop
    start: 2026-10-01T12:00:00Z
    duration: 3h
    ground_truth: One Anthropic key uses about 10x its usual tokens for 3 hours.
    effect: {type: usage_spike, provider: anthropic, key: apikey_01, multiplier: 10}
```

| Field | Meaning |
| --- | --- |
| `name` | Unique name, used in backtest results. |
| `start` | When the window opens. Needs a time zone, such as `Z`. |
| `duration` | How long the window stays open: a number and `s`, `m`, `h` or `d`. |
| `ground_truth` | What happened, in words, for the backtest table. |
| `effect` | What the simulator changes. `type` picks the effect, and `provider` is `anthropic` or `openai`. |

A window runs from `start` until start plus `duration`. The simulator refuses
to start if a field is missing, an effect type is unknown, or two scenarios
share a name.

## Effects

Usage effects change the usage buckets that start inside the window. The
collectors fetch hourly buckets; a daily bucket changes only when its
midnight start falls inside a window. Outage effects change requests that
arrive inside the window, by the simulator's clock. Cost reports do not
change.

| Type | Kind | Fields | What changes |
| --- | --- | --- | --- |
| `usage_spike` | usage | `key`, `multiplier` | The key reports usage every hour, with its token and request counts multiplied. |
| `new_model` | usage | `key`, `model` | The key reports usage every hour, on `model`. |
| `usage_drift` | usage | `multiplier` | Every row's tokens rise steadily from 1x at the start to `multiplier` at the end. |
| `dormant_key_wake` | usage | `key` | The key, which the baseline never uses, reports usage every hour. |
| `cache_hit_collapse` | usage | none | Cached input tokens move to uncached input; the input total stays the same. |
| `probe_outage` | outage | `timeout_share`, `delay_seconds` | Message requests wait `delay_seconds` (a `timeout_share` of them) or get a 500. |
| `collector_outage` | outage | none | Usage and cost requests get a 503. |

## Shipped scenarios

| Name | Window (UTC) | Effect |
| --- | --- | --- |
| runaway_loop | 1 Oct 12:00, 3h | Anthropic `apikey_01` at 10x |
| new_model | 5 Oct, 1d | `claude-opus-6` on Anthropic `apikey_02` |
| provider_outage | 8 Oct 10:00, 3h | Anthropic message endpoint: 30% wait 35s, the rest get a 500 |
| collector_outage | 9 Oct 00:00, 6h | OpenAI usage and cost endpoints answer 503 |
| dormant_key_wakes | 12 Oct 09:00, 6h | Anthropic `apikey_05` starts reporting usage |
| cache_hit_collapse | 13 Oct 00:00, 12h | Anthropic cache reads drop to zero |
| slow_usage_drift | 15 Oct 00:00, 14d | OpenAI usage rises to 1.5x |

All dates are in 2026. The windows do not overlap.

## In code

`create_app(seed, scenarios, clock, sleep)` builds a simulator. Leave
`seed` and `scenarios` out to use `SEED` and `SCENARIOS_FILE`; pass
`scenarios=[]` for the clean baseline. `clock` decides which outages are
active, and `sleep` is how a request waits out a delay. Tests pass a fixed
clock and a `sleep` that records its delays without waiting.
