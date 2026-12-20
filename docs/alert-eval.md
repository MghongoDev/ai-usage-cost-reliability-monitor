# Alert evaluation

The backtest runs the real cycle over simulated October 2026 and measures, for
each incident in `scenarios.yaml`, whether it alerted, how long that took, and
which rule caught it. It also counts false alerts over 30 clean days.
[ADR-0016](adr/0016-the-backtest-measures-the-real-cycle.md) explains the
design.

## Results

The table below comes from the report seed, which is never used for tuning.
CI fails a pull request that would change it.

<!-- backtest seed=7 start -->
Seed 7. Tuning seed 42.

| Incident | Window (UTC) | Alerted | Delay | Caught by | Also fired |
| --- | --- | --- | --- | --- | --- |
| runaway_loop | 01 Oct 12:00, 3h | yes | 1h 15m | usage.anomaly |  |
| new_model | 05 Oct 00:00, 1d | yes | 15m | inventory.new_entity |  |
| provider_outage | 08 Oct 10:00, 3h | yes | 15m | slo.burn |  |
| collector_outage | 09 Oct 00:00, 6h | yes | 1h | monitor.collector_stale |  |
| dormant_key_wakes | 12 Oct 09:00, 6h | yes | 15m | inventory.dormant_key |  |
| cache_hit_collapse | 13 Oct 00:00, 12h | no |  | known miss: a cache rule that alerts when a provider's share of cached input tokens falls far below its usual share; total tokens do not change, so usage.anomaly cannot see it |  |
| slow_usage_drift | 15 Oct 00:00, 14d | yes | 3d 21h 15m | usage.anomaly |  |

False alerts on 30 clean days: 0, with 10 allowed. The clean run also raised 16 expected alerts.
<!-- backtest seed=7 end -->

## How alerts are counted

`backtest.yaml` sets the seeds, the dates and the false-alert limit. Those, the
counting rules below and the expected alerts were committed before any full
backtest ran. The known miss was added after the tuning run.

- **False alert:** a fire notice during the 30 clean days. Alerts listed under
  `expected_on_clean_data` do not count, because they describe the simulator's
  data correctly: every key breaks the naming pattern, and four Anthropic keys
  are never used. Each may fire once; a second fire counts as false. That list
  was written after a first short run showed the naming alerts.
- **Detection:** the first fire notice during an incident's window, or in the
  day after it, that names the incident's provider, and its key when the
  incident has one. An alert about the whole provider, with no key, also
  counts. An alert that the clean run on the same seed also raises, during
  the same span of days, does not count as a detection.
- **Detection delay:** the time from the start of the window to that notice.
  Cycles run every 15 minutes, so the delay is a multiple of 15 minutes.
- **Known miss:** an incident no rule caught. `backtest.yaml` names the rule
  that would catch it. A miss without one fails the backtest.

The false-alert limit is 10 fire notices in 30 days. It was set before the
first run.

## How to run

The backtest needs an empty Postgres server it can create databases on, such
as the one `make up` starts. It takes about 25 minutes on 8 cores.

```bash
make backtest                  # the report seed; prints the table
make backtest ARGS=--check     # fails if the table above would change
make backtest ARGS=--write     # updates the table above
make backtest SEED=42          # the tuning seed
```

Change a threshold only after a run on the tuning seed, then regenerate the
table with `ARGS=--write` and commit both.

## Tuning run

Thresholds are tuned on seed 42. This is the last tuning run, kept as a record.
CI does not check it.

<!-- backtest seed=42 start -->
Seed 42. Tuning seed 42.

| Incident | Window (UTC) | Alerted | Delay | Caught by | Also fired |
| --- | --- | --- | --- | --- | --- |
| runaway_loop | 01 Oct 12:00, 3h | yes | 1h 15m | usage.anomaly |  |
| new_model | 05 Oct 00:00, 1d | yes | 15m | inventory.new_entity |  |
| provider_outage | 08 Oct 10:00, 3h | yes | 15m | slo.burn |  |
| collector_outage | 09 Oct 00:00, 6h | yes | 1h | monitor.collector_stale |  |
| dormant_key_wakes | 12 Oct 09:00, 6h | yes | 15m | inventory.dormant_key |  |
| cache_hit_collapse | 13 Oct 00:00, 12h | no |  | known miss: a cache rule that alerts when a provider's share of cached input tokens falls far below its usual share; total tokens do not change, so usage.anomaly cannot see it |  |
| slow_usage_drift | 15 Oct 00:00, 14d | yes | 7d 3h 15m | usage.anomaly |  |

False alerts on 30 clean days: 0, with 10 allowed. The clean run also raised 16 expected alerts.
<!-- backtest seed=42 end -->
