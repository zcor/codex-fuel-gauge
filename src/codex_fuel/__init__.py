"""Public API for Codex Fuel Gauge."""

from .calculations import (
    BacktestResult,
    ForecastSnapshot,
    GaugeResult,
    PacingResult,
    ProbabilityEstimate,
    TargetResult,
    backtest_forecasts,
    calculate_gauge,
    conditional_reset_probability,
    parse_reset_label,
    pace_window,
    reset_opportunistic_target,
    reset_probability_from_dates,
)

__all__ = [
    "BacktestResult",
    "ForecastSnapshot",
    "GaugeResult",
    "PacingResult",
    "ProbabilityEstimate",
    "TargetResult",
    "backtest_forecasts",
    "calculate_gauge",
    "conditional_reset_probability",
    "parse_reset_label",
    "pace_window",
    "reset_opportunistic_target",
    "reset_probability_from_dates",
]

__version__ = "0.1.0"
