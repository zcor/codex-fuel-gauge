# Codex Fuel Gauge

Codex Fuel Gauge turns a locally observed quota percentage into two useful
markers:

- **even-use pace** — where usage would be if quota were consumed uniformly
  through the scheduled window;
- **reset-opportunistic target** — a deliberately hotter target that spends a
  bounded fraction of quota when an unscheduled reset looks plausible.

It does **not** log into ChatGPT, inspect Codex, automate a browser, read local
Codex files, or discover anyone's usage. You bring the current `used` percentage
and scheduled reset time. The package fetches only public reset signals.

## What the markers look like

![AI Fuel dashboard showing used quota, even-use pace, and reset-opportunistic targets](docs/ai-fuel-dashboard.png)

*Example integration in the private AI Fuel dashboard. This package supplies
the Codex pacing, probability, and target calculations; the surrounding
dashboard, Claude model, and provider-specific usage acquisition are not
included.*

```bash
python3 -m pip install git+https://github.com/zcor/codex-fuel-gauge.git

codex-fuel gauge \
  --used 14 \
  --reset-at 2026-08-05T08:45:00Z
```

Typical output:

```text
Used                         14.0%
Even-use pace                19.0%  (5.0 pp behind)
Reset-opportunistic target   40.0%
Hard reset before schedule   63.0%
Hard reset in next 7 days    78.0%
External forecast weight      0.0%  (collecting forward evidence)
```

Numbers above are illustrative. Add `--json` for machine-readable output.

## Why the external forecast is thinly used

The primary reset model is an empirical conditional-survival estimate built
from hard-reset dates published by
[codex-resets.com](https://codex-resets.com/). It asks:

> Of historical gaps that had already lasted this long, how many ended within
> the next *h* days?

A Beta(2, 2) prior keeps small samples from producing absurd certainty.

[willcodexquotareset.com](https://www.willcodexquotareset.com/) publishes a
48-hour heuristic forecast. Its own description calls it a transparent
heuristic, not a serious statistical model. Codex Fuel Gauge therefore gives
that signal **zero weight by default**. It can earn a blend only when locally
recorded, fixed-cadence forecasts meet all of these gates:

1. at least 12 matured, non-overlapping 48-hour forecasts;
2. at least 3 positive reset outcomes;
3. positive out-of-sample Brier skill versus the actuarial baseline.

Even then, the weight is capped at 25% and scaled by skill and sample
confidence. The external site's retrospective score-change history is not used
to unlock blending because those observations are event-selected.

Run `codex-fuel snapshot` every six hours to collect the public evidence needed
for a proper forward backtest. The command is throttled by default.

```bash
codex-fuel snapshot
codex-fuel backtest
```

No account or usage data is stored by `snapshot`; it records public forecast
probabilities, public reset timestamps, and the contemporaneous actuarial
baseline in a local JSON file.

## The calculation

With `R` minutes remaining in a `W`-minute quota window:

```text
even = 100 × (1 - R / W)
```

The opportunistic target is:

```text
ceiling = 100 - reserve × (1 - even / 100)
target  = even + risk_share × reset_probability × (ceiling - even)
```

The default reserve is 15 percentage points at the beginning of a window and
tapers to zero at the scheduled reset. The default risk share is 0.5. This
guarantees that the opportunistic target is never cooler than even pace and
never exceeds the reserve ceiling.

These are policy choices, not facts about OpenAI. Change them explicitly:

```bash
codex-fuel gauge \
  --used 42 \
  --reset-at 2026-08-05T08:45:00Z \
  --reserve 20 \
  --risk-share 0.35
```

## Commands

```text
codex-fuel gauge      calculate pacing and the two gauge markers
codex-fuel snapshot   fetch and store public signals at a fixed cadence
codex-fuel backtest   score matured external forecasts against reset events
codex-fuel sources    show cached public-source status
```

Useful options:

- `--window-minutes 10080` changes the scheduled quota-window length;
- `--observed-at ...` makes calculations reproducible;
- `--offline` prevents network access and uses cached public data;
- `--force` bypasses the six-hour public-source refresh throttle;
- `--state PATH` selects a state file;
- `--json` emits JSON.

Timestamps must include an offset or `Z`. State defaults to
`~/.local/state/codex-fuel/state.json`; set `CODEX_FUEL_HOME` or
`XDG_STATE_HOME` to relocate it.

Integrations that receive a human-readable reset label can normalize it before
calling the gauge. Timezone-qualified labels, relative countdowns, month/day,
weekday, and time-only forms are supported; an absolute label without a suffix
requires an explicit IANA timezone:

```python
from codex_fuel import parse_reset_label

reset_at = parse_reset_label(
    "Resets Sep 6 at 10:59am (America/Los_Angeles)",
    observed_at="2026-09-02T09:44:00Z",
)
```

## Python API

The calculations are independent of the network and state layers:

```python
from datetime import datetime, timezone

from codex_fuel import calculate_gauge

result = calculate_gauge(
    used_percent=14,
    observed_at=datetime(2026, 7, 30, 19, 0, tzinfo=timezone.utc),
    scheduled_reset_at=datetime(2026, 8, 5, 8, 45, tzinfo=timezone.utc),
    hard_reset_dates=[
        # ISO dates or datetime.date instances
        "2026-06-04",
        "2026-06-12",
        "2026-06-18",
        "2026-06-27",
        "2026-06-29",
        "2026-06-30",
        "2026-07-09",
        "2026-07-14",
        "2026-07-21",
        "2026-07-25",
        "2026-07-28",
        "2026-07-29",
    ],
)

print(result.target.target_used_percent)
```

See `codex_fuel.calculations` for the pure functions and dataclasses.

## Privacy and source etiquette

- The package has no credential, browser, cookie, keychain, or Codex-account
  code.
- The state file contains public-source observations only.
- HTTP reads are bounded, time-limited, identified with a project user agent,
  and cached for six hours by default.
- Reset announcement text is used transiently to distinguish hard resets from
  banked-reset grants and is not retained.

Both public sources are unofficial and may change or disappear. This project
is not affiliated with OpenAI, `codex-resets.com`, or
`willcodexquotareset.com`. Codex is a trademark of OpenAI. The output is a
planning aid, not a promise that a quota reset will occur.

## Development

Codex Fuel Gauge is standard-library-only at runtime.

```bash
git clone https://github.com/zcor/codex-fuel-gauge.git
cd codex-fuel-gauge
make check
```

Contributions and independent source adapters are welcome, provided they use
public data and preserve the privacy boundary.

MIT licensed.
