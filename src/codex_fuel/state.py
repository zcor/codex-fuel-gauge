"""Public-signal-only local state and polite source refresh orchestration."""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .calculations import (
    ForecastSnapshot,
    UTC,
    parse_timestamp,
    reset_probability_from_dates,
)
from .sources import fetch_external_forecast, fetch_reset_calendar

SCHEMA_VERSION = 1
DEFAULT_REFRESH_HOURS = 6
MAX_FORECAST_SNAPSHOTS = 2000


def iso_utc(value: dt.datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def default_state_path() -> Path:
    app_home = os.environ.get("CODEX_FUEL_HOME")
    if app_home:
        return Path(app_home).expanduser() / "state.json"
    state_home = os.environ.get("XDG_STATE_HOME")
    root = (
        Path(state_home).expanduser()
        if state_home
        else Path.home() / ".local" / "state"
    )
    return root / "codex-fuel" / "state.json"


def empty_state() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": None,
        "public_sources": {
            "codex-resets.com": {},
            "willcodexquotareset.com": {},
        },
        "reset_days": [],
        "reset_events": [],
        "forecast_snapshots": [],
        "latest_forecast": None,
    }


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return empty_state()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"cannot read state file {path}: {error}") from error
    if not isinstance(payload, dict):
        raise RuntimeError(f"state file {path} does not contain a JSON object")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise RuntimeError(
            f"unsupported state schema in {path}: {payload.get('schema_version')!r}"
        )
    base = empty_state()
    base.update(payload)
    base["public_sources"] = {
        **empty_state()["public_sources"],
        **(payload.get("public_sources") or {}),
    }
    return base


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = iso_utc(dt.datetime.now(tz=UTC))
    encoded = json.dumps(state, indent=2, sort_keys=True) + "\n"
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as handle:
            temporary_name = handle.name
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, path)
    finally:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _source_due(
    state: dict[str, Any],
    source: str,
    now: dt.datetime,
    refresh_hours: float,
) -> bool:
    status = (state.get("public_sources") or {}).get(source) or {}
    last_attempt = status.get("last_attempt_at")
    if not last_attempt:
        return True
    try:
        observed = parse_timestamp(last_attempt)
    except ValueError:
        return True
    return now - observed >= dt.timedelta(hours=refresh_hours)


def _source_status(
    state: dict[str, Any],
    source: str,
    now: dt.datetime,
    *,
    ok: bool,
    message: str,
) -> None:
    status = (state.setdefault("public_sources", {})).setdefault(source, {})
    status["last_attempt_at"] = iso_utc(now)
    status["status"] = "ok" if ok else "error"
    status["message"] = message
    if ok:
        status["last_success_at"] = iso_utc(now)


def _hard_reset_dates(state: dict[str, Any]) -> list[str]:
    return [
        str(row["reset_date"])
        for row in state.get("reset_days") or []
        if isinstance(row, dict) and row.get("hard_reset") and row.get("reset_date")
    ]


def refresh_public_state(
    state: dict[str, Any],
    *,
    now: str | dt.datetime | None = None,
    timeout: int = 12,
    force: bool = False,
    refresh_hours: float = DEFAULT_REFRESH_HOURS,
) -> tuple[dict[str, Any], list[str]]:
    """Refresh each public source independently and preserve prior good data."""
    current = parse_timestamp(now) if now is not None else dt.datetime.now(tz=UTC)
    messages: list[str] = []
    calendar_source = "codex-resets.com"
    if force or _source_due(state, calendar_source, current, refresh_hours):
        try:
            rows = fetch_reset_calendar(timeout=timeout)
        except RuntimeError as error:
            _source_status(
                state,
                calendar_source,
                current,
                ok=False,
                message=str(error),
            )
            messages.append(f"{calendar_source}: {error}")
        else:
            state["reset_days"] = [asdict(row) for row in rows]
            hard_count = sum(row.hard_reset for row in rows)
            banked_count = sum(row.banked_reset for row in rows)
            message = (
                f"recorded {hard_count} hard-reset day(s) and "
                f"{banked_count} banked-reset day(s)"
            )
            _source_status(state, calendar_source, current, ok=True, message=message)
            messages.append(f"{calendar_source}: {message}")
    else:
        messages.append(f"{calendar_source}: cached")

    forecast_source = "willcodexquotareset.com"
    if force or _source_due(state, forecast_source, current, refresh_hours):
        try:
            forecast = fetch_external_forecast(timeout=timeout)
        except RuntimeError as error:
            _source_status(
                state,
                forecast_source,
                current,
                ok=False,
                message=str(error),
            )
            messages.append(f"{forecast_source}: {error}")
        else:
            estimate = reset_probability_from_dates(
                _hard_reset_dates(state),
                forecast.observed_at,
                2.0,
                include_observed_date=True,
            )
            baseline = (
                estimate.probability_percent / 100 if estimate is not None else None
            )
            snapshot = forecast.as_snapshot(baseline)
            serialized_snapshot = {
                "source": snapshot.source,
                "observed_at": iso_utc(snapshot.observed_at),
                "probability": snapshot.probability,
                "baseline_probability": snapshot.baseline_probability,
                "horizon_hours": snapshot.horizon_hours,
                "reset_announced": snapshot.reset_announced,
            }
            snapshots = [
                row
                for row in state.get("forecast_snapshots") or []
                if isinstance(row, dict)
                and row.get("observed_at") != serialized_snapshot["observed_at"]
            ]
            snapshots.append(serialized_snapshot)
            snapshots.sort(key=lambda row: str(row.get("observed_at") or ""))
            state["forecast_snapshots"] = snapshots[-MAX_FORECAST_SNAPSHOTS:]

            reset_events = {
                str(value) for value in state.get("reset_events") or [] if value
            }
            reset_events.update(iso_utc(value) for value in forecast.reset_events)
            state["reset_events"] = sorted(reset_events)
            state["latest_forecast"] = {
                **serialized_snapshot,
                "latest_reset_at": (
                    iso_utc(forecast.latest_reset_at)
                    if forecast.latest_reset_at
                    else None
                ),
                "breakdown": list(forecast.breakdown),
            }
            message = (
                f"recorded {forecast.probability * 100:.0f}% "
                "forecast for the next 48 hours"
            )
            _source_status(state, forecast_source, current, ok=True, message=message)
            messages.append(f"{forecast_source}: {message}")
    else:
        messages.append(f"{forecast_source}: cached")
    return state, messages


def forecast_snapshots(state: dict[str, Any]) -> list[ForecastSnapshot]:
    rows: list[ForecastSnapshot] = []
    for row in state.get("forecast_snapshots") or []:
        if not isinstance(row, dict):
            continue
        try:
            rows.append(
                ForecastSnapshot(
                    observed_at=parse_timestamp(row["observed_at"]),
                    probability=float(row["probability"]),
                    baseline_probability=(
                        float(row["baseline_probability"])
                        if row.get("baseline_probability") is not None
                        else None
                    ),
                    horizon_hours=int(row.get("horizon_hours") or 48),
                    source=str(row.get("source") or "willcodexquotareset.com"),
                    reset_announced=bool(row.get("reset_announced")),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def latest_forecast_snapshot(
    state: dict[str, Any],
    *,
    now: str | dt.datetime | None = None,
    maximum_age_hours: float = 8,
) -> ForecastSnapshot | None:
    current = parse_timestamp(now) if now is not None else dt.datetime.now(tz=UTC)
    rows = forecast_snapshots(state)
    if not rows:
        return None
    latest = max(rows, key=lambda row: row.observed_at)
    if latest.observed_at > current + dt.timedelta(minutes=10):
        return None
    if current - latest.observed_at > dt.timedelta(hours=maximum_age_hours):
        return None
    return latest


def reset_event_times(state: dict[str, Any]) -> list[dt.datetime]:
    precise: list[dt.datetime] = []
    for value in state.get("reset_events") or []:
        try:
            precise.append(parse_timestamp(value))
        except ValueError:
            continue
    precise_dates = {value.date() for value in precise}
    dated = [
        dt.datetime.combine(dt.date.fromisoformat(value), dt.time(hour=12), tzinfo=UTC)
        for value in _hard_reset_dates(state)
        if dt.date.fromisoformat(value) not in precise_dates
    ]
    return sorted({*precise, *dated})


def hard_reset_dates(state: dict[str, Any]) -> list[str]:
    return sorted(set(_hard_reset_dates(state)))
