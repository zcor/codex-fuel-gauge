"""Command-line interface for public-signal quota pacing."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .calculations import (
    UTC,
    backtest_forecasts,
    calculate_gauge,
    parse_timestamp,
)
from .state import (
    DEFAULT_REFRESH_HOURS,
    default_state_path,
    forecast_snapshots,
    hard_reset_dates,
    latest_forecast_snapshot,
    load_state,
    refresh_public_state,
    reset_event_times,
    save_state,
)


def _add_state_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--state",
        type=Path,
        default=default_state_path(),
        help="public-signal state file (default: %(default)s)",
    )


def _add_json_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json", action="store_true", help="emit machine-readable JSON"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-fuel",
        description=(
            "Bring-your-own-usage pacing and cautious reset-probability "
            "targets for Codex quotas."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    gauge = commands.add_parser(
        "gauge", help="calculate even-use and reset-opportunistic markers"
    )
    gauge.add_argument(
        "--used",
        type=float,
        required=True,
        help="locally observed quota used percentage (0-100)",
    )
    gauge.add_argument(
        "--reset-at",
        required=True,
        help="scheduled reset timestamp with offset or Z",
    )
    gauge.add_argument(
        "--observed-at",
        help="observation timestamp with offset or Z (default: now)",
    )
    gauge.add_argument(
        "--window-minutes",
        type=float,
        default=7 * 24 * 60,
        help="scheduled quota-window length (default: %(default)s)",
    )
    gauge.add_argument(
        "--reserve",
        type=float,
        default=15.0,
        help="initial quota reserve percentage points (default: %(default)s)",
    )
    gauge.add_argument(
        "--risk-share",
        type=float,
        default=0.5,
        help="fraction of probability-weighted headroom to spend (default: %(default)s)",
    )
    gauge.add_argument(
        "--offline",
        action="store_true",
        help="do not refresh public sources",
    )
    gauge.add_argument(
        "--force",
        action="store_true",
        help="bypass the public-source refresh throttle",
    )
    gauge.add_argument(
        "--refresh-hours",
        type=float,
        default=DEFAULT_REFRESH_HOURS,
        help="minimum interval between public-source attempts (default: %(default)s)",
    )
    gauge.add_argument(
        "--timeout",
        type=int,
        default=12,
        help="per-source network timeout in seconds (default: %(default)s)",
    )
    _add_state_option(gauge)
    _add_json_option(gauge)

    snapshot = commands.add_parser(
        "snapshot", help="record one throttled public forecast observation"
    )
    snapshot.add_argument(
        "--force",
        action="store_true",
        help="bypass the public-source refresh throttle",
    )
    snapshot.add_argument(
        "--refresh-hours",
        type=float,
        default=DEFAULT_REFRESH_HOURS,
        help="minimum interval between attempts (default: %(default)s)",
    )
    snapshot.add_argument(
        "--timeout",
        type=int,
        default=12,
        help="per-source network timeout in seconds (default: %(default)s)",
    )
    _add_state_option(snapshot)
    _add_json_option(snapshot)

    backtest = commands.add_parser("backtest", help="score matured external forecasts")
    backtest.add_argument(
        "--at",
        help="score as of an offset-aware timestamp (default: now)",
    )
    _add_state_option(backtest)
    _add_json_option(backtest)

    sources = commands.add_parser("sources", help="show cached public-source status")
    _add_state_option(sources)
    _add_json_option(sources)
    return parser


def _refresh(
    path: Path,
    *,
    timeout: int,
    force: bool,
    refresh_hours: float,
) -> tuple[dict[str, Any], list[str]]:
    state = load_state(path)
    state, messages = refresh_public_state(
        state,
        timeout=timeout,
        force=force,
        refresh_hours=refresh_hours,
    )
    save_state(path, state)
    return state, messages


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _command_snapshot(args: argparse.Namespace) -> int:
    state, messages = _refresh(
        args.state,
        timeout=args.timeout,
        force=args.force,
        refresh_hours=args.refresh_hours,
    )
    payload = {
        "state": str(args.state),
        "messages": messages,
        "hard_reset_days": len(hard_reset_dates(state)),
        "forecast_snapshots": len(forecast_snapshots(state)),
        "public_sources": state.get("public_sources") or {},
    }
    if args.json:
        _print_json(payload)
    else:
        for message in messages:
            print(message)
        print(f"State: {args.state}")
        print(f"Hard-reset days: {payload['hard_reset_days']}")
        print(f"Forecast snapshots: {payload['forecast_snapshots']}")
    return 0


def _command_backtest(args: argparse.Namespace) -> int:
    state = load_state(args.state)
    now = parse_timestamp(args.at) if args.at else dt.datetime.now(tz=UTC)
    result = backtest_forecasts(
        forecast_snapshots(state),
        reset_event_times(state),
        now=now,
    )
    payload = asdict(result)
    if args.json:
        _print_json(payload)
    else:
        print(f"Cohort: {result.cohort}")
        print(f"Matured forecasts: {result.sample_size}/{result.required_samples}")
        print(
            "Positive outcomes: "
            f"{result.positive_outcomes}/"
            f"{result.required_positive_outcomes}"
        )
        print(
            "Site Brier: "
            f"{result.site_brier if result.site_brier is not None else 'n/a'}"
        )
        print(
            "Baseline Brier: "
            f"{result.baseline_brier if result.baseline_brier is not None else 'n/a'}"
        )
        print(
            "Brier skill: "
            f"{result.brier_skill if result.brier_skill is not None else 'n/a'}"
        )
        print(f"Blend weight: {result.blend_weight * 100:.1f}%")
        print(f"Gate: {result.reason}")
    return 0


def _command_sources(args: argparse.Namespace) -> int:
    state = load_state(args.state)
    payload = {
        "state": str(args.state),
        "updated_at": state.get("updated_at"),
        "public_sources": state.get("public_sources") or {},
        "hard_reset_days": len(hard_reset_dates(state)),
        "forecast_snapshots": len(forecast_snapshots(state)),
    }
    if args.json:
        _print_json(payload)
    else:
        for source, status in payload["public_sources"].items():
            print(f"{source}: {status.get('status', 'never fetched')}")
            if status.get("message"):
                print(f"  {status['message']}")
            if status.get("last_success_at"):
                print(f"  last success: {status['last_success_at']}")
        print(f"State: {args.state}")
    return 0


def _command_gauge(args: argparse.Namespace) -> int:
    messages: list[str] = []
    if args.offline:
        state = load_state(args.state)
    else:
        state, messages = _refresh(
            args.state,
            timeout=args.timeout,
            force=args.force,
            refresh_hours=args.refresh_hours,
        )
    observed = (
        parse_timestamp(args.observed_at)
        if args.observed_at
        else dt.datetime.now(tz=UTC)
    )
    dates = hard_reset_dates(state)
    if len(dates) < 6:
        raise RuntimeError(
            "fewer than six hard-reset dates are cached; run "
            "`codex-fuel snapshot --force` while online"
        )
    backtest = backtest_forecasts(
        forecast_snapshots(state),
        reset_event_times(state),
        now=observed,
    )
    external = latest_forecast_snapshot(state, now=observed)
    result = calculate_gauge(
        used_percent=args.used,
        observed_at=observed,
        scheduled_reset_at=args.reset_at,
        hard_reset_dates=dates,
        window_minutes=args.window_minutes,
        reserve_percent=args.reserve,
        risk_share=args.risk_share,
        external_forecast=external,
        external_backtest=backtest,
    )
    payload = {
        **asdict(result),
        "external_backtest": asdict(backtest),
        "public_source_messages": messages,
        "state": str(args.state),
        "privacy": "usage percentage supplied by operator; not collected",
    }
    if args.json:
        _print_json(payload)
        return 0
    pacing = result.pacing
    print(f"Used                         {pacing.used_percent:5.1f}%")
    print(
        f"Even-use pace                "
        f"{pacing.expected_used_percent:5.1f}%  "
        f"({abs(pacing.delta_percent_points):.1f} pp {pacing.direction})"
    )
    print(f"Reset-opportunistic target   {result.target.target_used_percent:5.1f}%")
    print(
        f"Hard reset before schedule   "
        f"{result.before_scheduled_probability_percent:5.1f}%"
    )
    print(
        f"Hard reset in next 7 days    "
        f"{result.next_seven_days.probability_percent:5.1f}%"
    )
    if result.external_probability_percent is None:
        print("External 48-hour forecast       n/a")
    else:
        print(
            f"External 48-hour forecast     {result.external_probability_percent:5.1f}%"
        )
    print(
        f"External forecast weight      "
        f"{result.external_blend_weight_percent:5.1f}%  "
        f"({backtest.reason})"
    )
    print(
        f"Reserve ceiling               {result.target.reserve_ceiling_percent:5.1f}%"
    )
    print("Unofficial planning aid; usage percentage was supplied by the operator.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "gauge":
            return _command_gauge(args)
        if args.command == "snapshot":
            return _command_snapshot(args)
        if args.command == "backtest":
            return _command_backtest(args)
        if args.command == "sources":
            return _command_sources(args)
    except (RuntimeError, ValueError) as error:
        print(f"codex-fuel: {error}", file=sys.stderr)
        return 2
    parser.error(f"unknown command: {args.command}")
    return 2
