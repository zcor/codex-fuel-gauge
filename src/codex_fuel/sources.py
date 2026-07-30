"""Bounded adapters for unofficial public Codex reset sources."""

from __future__ import annotations

import datetime as dt
import html
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .calculations import ForecastSnapshot, UTC, parse_timestamp

RESET_CALENDAR_URL = "https://codex-resets.com/"
EXTERNAL_FORECAST_URL = "https://www.willcodexquotareset.com/api/forecast"
USER_AGENT = (
    "codex-fuel-gauge/0.1 (+https://github.com/zcor/codex-fuel-gauge; public-data-only)"
)


@dataclass(frozen=True)
class ResetDay:
    reset_date: str
    hard_reset: bool
    banked_reset: bool
    event_count: int


@dataclass(frozen=True)
class PublicForecast:
    observed_at: dt.datetime
    probability: float
    horizon_hours: int
    reset_announced: bool
    latest_reset_at: dt.datetime | None
    reset_events: tuple[dt.datetime, ...]
    breakdown: tuple[dict[str, int | str], ...]

    def as_snapshot(self, baseline_probability: float | None) -> ForecastSnapshot:
        return ForecastSnapshot(
            observed_at=self.observed_at,
            probability=self.probability,
            baseline_probability=baseline_probability,
            horizon_hours=self.horizon_hours,
            reset_announced=self.reset_announced,
        )


def _request(url: str, timeout: int, max_bytes: int) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "application/json, text/html;q=0.9",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = response.read(max_bytes + 1)
    except HTTPError as error:
        raise RuntimeError(f"public source returned HTTP {error.code}") from None
    except (URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", "network error")
        raise RuntimeError(
            f"public source request failed: {type(reason).__name__}"
        ) from None
    if len(payload) > max_bytes:
        raise RuntimeError("public source response exceeded size limit")
    return payload


def fetch_text(url: str, *, timeout: int = 12, max_bytes: int = 2 * 1024 * 1024) -> str:
    return _request(url, timeout, max_bytes).decode("utf-8", errors="replace")


def fetch_json(
    url: str, *, timeout: int = 12, max_bytes: int = 5 * 1024 * 1024
) -> dict[str, Any]:
    try:
        result = json.loads(_request(url, timeout, max_bytes))
    except json.JSONDecodeError:
        raise RuntimeError("public source returned invalid JSON") from None
    if not isinstance(result, dict):
        raise RuntimeError("public source returned a non-object JSON value")
    return result


def parse_reset_calendar(page: str) -> list[ResetDay]:
    """Extract reset days and discard announcement text after classification."""
    rows: list[ResetDay] = []
    for tag_match in re.finditer(r"<a\s+[^>]*>", page, re.IGNORECASE | re.DOTALL):
        tag = tag_match.group(0)

        def attribute(name: str) -> str | None:
            match = re.search(rf'\b{name}="([^"]*)"', tag, re.IGNORECASE | re.DOTALL)
            return html.unescape(match.group(1)) if match else None

        classes = (attribute("class") or "").split()
        if "cg-cell" not in classes:
            continue
        reset_date = attribute("data-date")
        snippet = " ".join((attribute("data-snippet") or "").split())
        count_text = attribute("data-count") or "1"
        try:
            parsed_date = dt.date.fromisoformat(reset_date or "")
            event_count = max(int(count_text), 1)
        except (ValueError, TypeError):
            continue
        lower = snippet.lower()
        banked = bool(
            re.search(
                r"banked reset|\breset bank\b|"
                r"reset (?:in)?to (?:your|everyone(?:'s)?)?\s*bank|"
                r"into (?:your|the) (?:reset )?bank|"
                r"credit (?:one|an) additional reset",
                lower,
            )
        )
        hard_signal = bool(
            re.search(
                r"hard reset|full reset|fully reset|"
                r"reset (?:usage|rate) limits|"
                r"(?:usage|rate) limits "
                r"(?:have been |will be |are |were )?reset|"
                r"reset everyone(?:'s)? (?:codex )?(?:usage )?limits",
                lower,
            )
        )
        rows.append(
            ResetDay(
                reset_date=parsed_date.isoformat(),
                hard_reset=hard_signal or not banked,
                banked_reset=banked,
                event_count=event_count,
            )
        )
    return rows


def _completed_reset_times(
    payload: dict[str, Any], fetched_at: dt.datetime
) -> tuple[dt.datetime, ...]:
    result: set[dt.datetime] = set()
    for event in payload.get("resetEvents") or []:
        if not isinstance(event, dict):
            continue
        assessment = event.get("tweetAssessment")
        category = (
            str(assessment.get("category") or "")
            if isinstance(assessment, dict)
            else ""
        )
        persisted = str(event.get("persistedResetStatus") or "")
        try:
            effective = (
                parse_timestamp(event["effectiveAt"])
                if event.get("effectiveAt")
                else None
            )
            published = (
                parse_timestamp(event["pubDate"]) if event.get("pubDate") else None
            )
        except ValueError:
            continue
        completed = persisted == "completed" or category in {
            "reset_completed",
            "reset_announced",
        }
        if persisted == "pending" and effective and effective <= fetched_at:
            completed = True
        event_at = effective or published
        if completed and event_at and event_at <= fetched_at:
            result.add(event_at)
    forecast = payload.get("forecast")
    latest_value = forecast.get("latestResetAt") if isinstance(forecast, dict) else None
    if latest_value:
        try:
            latest = parse_timestamp(latest_value)
        except ValueError:
            latest = None
        if latest and latest <= fetched_at:
            result.add(latest)
    return tuple(sorted(result))


def parse_external_forecast(
    payload: dict[str, Any],
    *,
    now: str | dt.datetime | None = None,
) -> PublicForecast:
    """Parse only the public numeric forecast fields needed by the model."""
    try:
        fetched = parse_timestamp(payload["fetchedAt"])
    except (KeyError, ValueError) as error:
        raise RuntimeError("external forecast timestamp was missing") from error
    current = parse_timestamp(now) if now is not None else dt.datetime.now(tz=UTC)
    if fetched < current - dt.timedelta(hours=24):
        raise RuntimeError("external forecast timestamp was stale")
    if fetched > current + dt.timedelta(minutes=10):
        raise RuntimeError("external forecast timestamp was in the future")
    forecast = payload.get("forecast")
    if not isinstance(forecast, dict):
        raise RuntimeError("external forecast omitted its forecast object")
    try:
        probability = float(forecast["score"]) / 100
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("external forecast omitted a numeric score") from error
    if not 0 <= probability <= 1:
        raise RuntimeError("external forecast probability was out of range")
    breakdown: list[dict[str, int | str]] = []
    for row in forecast.get("breakdown") or []:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or "")[:80]
        try:
            points = int(row.get("points", 0))
        except (TypeError, ValueError):
            continue
        if label:
            breakdown.append({"label": label, "points": points})
    latest = None
    if forecast.get("latestResetAt"):
        try:
            latest = parse_timestamp(forecast["latestResetAt"])
        except ValueError:
            pass
    return PublicForecast(
        observed_at=fetched,
        probability=probability,
        horizon_hours=48,
        reset_announced=bool(forecast.get("resetAnnounced")),
        latest_reset_at=latest,
        reset_events=_completed_reset_times(payload, fetched),
        breakdown=tuple(breakdown[:20]),
    )


def fetch_reset_calendar(*, timeout: int = 12) -> list[ResetDay]:
    rows = parse_reset_calendar(fetch_text(RESET_CALENDAR_URL, timeout=timeout))
    if len(rows) < 5 or not any(row.hard_reset for row in rows):
        raise RuntimeError("public reset calendar did not expose usable history")
    return rows


def fetch_external_forecast(*, timeout: int = 12) -> PublicForecast:
    return parse_external_forecast(fetch_json(EXTERNAL_FORECAST_URL, timeout=timeout))
