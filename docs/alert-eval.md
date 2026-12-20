# Alert evaluation table

The backtest harness (`src/monitor/backtest.py`) runs the full pipeline
(collector, probe, rules) over the injected simulator scenarios, plus 30
clean days, and records, per incident: whether it alerted, the detection
delay, and which rule caught it.

The false-alert budget on clean data is 10. The table is the honest
measurement of alert quality: do not extend thresholds on memory alone —
run a backtest on one seed and review the table on another.

## How to run

```bash
uv run monitor rules
```

For the full backtest harness:

```bash
uv run python -m monitor.backtest
```

The per-incident table lands in this file after a backtest run.

## How alerts are counted

`backtest.yaml` sets the seeds, the dates and the false-alert limit. It was
committed before any full backtest ran.

- **False alert:** a fire notice during the 30 clean days. Alerts listed under
  `expected_on_clean_data` do not count, because they describe the simulator's
  data correctly: every key breaks the naming pattern, and four Anthropic keys
  are never used. That list was written after a first short run showed the
  naming alerts.
- **Detection:** the first fire notice during an incident's window, or in the
  day after it, that names the incident's provider, and its key when the
  incident has one. An alert that the clean run on the same seed also raises
  does not count as a detection.
- **Detection delay:** the time from the start of the window to that notice.
  Cycles run every 15 minutes, so the delay is a multiple of 15 minutes.

## Contract

Each injected incident must either alert with a measured delay, or be
documented as a known miss with the rule that would catch it. The
false-alert count on the clean period must fall within the budget committed
before looking.
