"""Pure quota-pacing, reset-probability, and forecast-scoring calculations."""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc


@dataclass(frozen=True)
class PacingResult:
    used_percent: float
    expected_used_percent: float
    delta_percent_points: float
    direction: str
    remaining_minutes: float
    window_minutes: float


@dataclass(frozen=True)
class ProbabilityEstimate:
    probability_percent: float
    lower_90_percent: float
    upper_90_percent: float
    successes: int
    sample_size: int


@dataclass(frozen=True)
class TargetResult:
    target_used_percent: float
    reserve_ceiling_percent: float
    reserve_percent: float
    risk_share: float


@dataclass(frozen=True)
class ForecastSnapshot:
    observed_at: dt.datetime
    probability: float
    baseline_probability: float | None
    horizon_hours: int = 48
    source: str = "willcodexquotareset.com"
    reset_announced: bool = False


@dataclass(frozen=True)
class BacktestResult:
    sample_size: int
    required_samples: int
    positive_outcomes: int
    required_positive_outcomes: int
    site_brier: float | None
    baseline_brier: float | None
    brier_skill: float | None
    eligible: bool
    reason: str
    blend_weight: float
    cohort: str = "non-overlapping matured forecasts"


@dataclass(frozen=True)
class GaugeResult:
    pacing: PacingResult
    target: TargetResult
    last_hard_reset: str
    days_since_last_hard_reset: float
    scheduled_horizon_days: int
    actuarial_before_scheduled: ProbabilityEstimate
    before_scheduled_probability_percent: float
    next_seven_days: ProbabilityEstimate
    actuarial_48h: ProbabilityEstimate
    external_probability_percent: float | None
    external_scaled_probability_percent: float | None
    external_blend_weight_percent: float
    external_blended_48h_probability_percent: float | None
    hard_reset_days: int
    gap_count: int
    unofficial: bool = True


def parse_timestamp(value: str | dt.datetime) -> dt.datetime:
    """Parse an offset-aware ISO timestamp and normalize it to UTC."""
    if isinstance(value, dt.datetime):
        parsed = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        try:
            parsed = dt.datetime.fromisoformat(text)
        except ValueError as error:
            raise ValueError(f"invalid ISO timestamp: {value!r}") from error
    if parsed.tzinfo is None:
        raise ValueError("timestamps must include an offset or Z")
    return parsed.astimezone(UTC)


def parse_reset_label(
    label: str,
    observed_at: str | dt.datetime,
    *,
    default_timezone: str | None = None,
) -> dt.datetime:
    """Normalize a provider reset label to an aware UTC timestamp.

    Relative labels need no timezone. Absolute labels must either end with an
    IANA timezone in parentheses or be accompanied by ``default_timezone``.
    Supported absolute forms include full dates, month/day labels, weekdays,
    and time-only labels.
    """
    text = str(label).strip()
    if not text or len(text) > 160:
        raise ValueError("reset label must contain 1-160 characters")
    observed = parse_timestamp(observed_at)
    relative = re.search(
        r"resets?\s+in\s+(?:(\d+)\s*(?:hours?|hrs?|h))?(?:\s*(\d+)\s*(?:minutes?|mins?|m))?",
        text,
        re.IGNORECASE,
    )
    if relative and (relative.group(1) or relative.group(2)):
        return observed + dt.timedelta(
            hours=int(relative.group(1) or 0),
            minutes=int(relative.group(2) or 0),
        )

    timezone_name = default_timezone
    timezone_suffix = re.search(r"\s*\(([^()]+)\)\s*$", text)
    if timezone_suffix:
        timezone_name = timezone_suffix.group(1).strip()
        text = text[: timezone_suffix.start()].strip()
    if not timezone_name:
        raise ValueError("absolute reset labels require an IANA timezone")
    try:
        reset_timezone = ZoneInfo(timezone_name)
    except (KeyError, ValueError) as error:
        raise ValueError(f"unknown IANA timezone: {timezone_name!r}") from error

    absolute = re.sub(r"^resets?\s+", "", text, flags=re.IGNORECASE)
    absolute = re.sub(r"\s+at\s+", " ", absolute, flags=re.IGNORECASE)
    absolute = re.sub(r"(?<=\d)(am|pm)\b", r" \1", absolute, flags=re.IGNORECASE)
    local_observed = observed.astimezone(reset_timezone)

    for fmt in (
        "%b %d, %Y %I:%M %p",
        "%B %d, %Y %I:%M %p",
        "%b %d, %Y %I %p",
        "%B %d, %Y %I %p",
    ):
        try:
            parsed = dt.datetime.strptime(absolute, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=reset_timezone).astimezone(UTC)

    for fmt in (
        "%Y %b %d, %I:%M %p",
        "%Y %B %d, %I:%M %p",
        "%Y %b %d %I:%M %p",
        "%Y %B %d %I:%M %p",
        "%Y %b %d %I %p",
        "%Y %B %d %I %p",
    ):
        try:
            parsed = dt.datetime.strptime(f"{local_observed.year} {absolute}", fmt)
        except ValueError:
            continue
        reset = parsed.replace(tzinfo=reset_timezone)
        if reset < local_observed - dt.timedelta(hours=1):
            try:
                reset = reset.replace(year=reset.year + 1)
            except ValueError as error:
                raise ValueError("reset label has no valid next occurrence") from error
        return reset.astimezone(UTC)

    weekday_match = re.fullmatch(
        r"(Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)\s+(.+)",
        absolute,
        flags=re.IGNORECASE,
    )
    if weekday_match:
        weekday_names = {
            "mon": 0,
            "monday": 0,
            "tue": 1,
            "tuesday": 1,
            "wed": 2,
            "wednesday": 2,
            "thu": 3,
            "thursday": 3,
            "fri": 4,
            "friday": 4,
            "sat": 5,
            "saturday": 5,
            "sun": 6,
            "sunday": 6,
        }
        for fmt in ("%I:%M %p", "%I %p"):
            try:
                parsed = dt.datetime.strptime(weekday_match.group(2), fmt)
            except ValueError:
                continue
            weekday = weekday_names[weekday_match.group(1).lower()]
            days_ahead = (weekday - local_observed.weekday()) % 7
            reset = dt.datetime.combine(
                local_observed.date() + dt.timedelta(days=days_ahead),
                parsed.time(),
                tzinfo=reset_timezone,
            )
            if reset < local_observed - dt.timedelta(minutes=1):
                reset += dt.timedelta(days=7)
            return reset.astimezone(UTC)

    for fmt in ("%I:%M %p", "%I %p"):
        try:
            parsed = dt.datetime.strptime(absolute, fmt)
        except ValueError:
            continue
        reset = dt.datetime.combine(
            local_observed.date(),
            parsed.time(),
            tzinfo=reset_timezone,
        )
        if reset < local_observed - dt.timedelta(minutes=1):
            reset += dt.timedelta(days=1)
        return reset.astimezone(UTC)

    raise ValueError(f"unrecognized reset label: {label!r}")


def parse_date(value: str | dt.date | dt.datetime) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.astimezone(UTC).date() if value.tzinfo else value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as error:
        raise ValueError(f"invalid ISO date: {value!r}") from error


def pace_window(
    used_percent: float,
    observed_at: str | dt.datetime,
    scheduled_reset_at: str | dt.datetime,
    window_minutes: float = 7 * 24 * 60,
    deadband_pp: float = 2.0,
) -> PacingResult:
    """Compare observed usage with a flat allocation through a known window."""
    observed = parse_timestamp(observed_at)
    reset = parse_timestamp(scheduled_reset_at)
    if window_minutes <= 0:
        raise ValueError("window_minutes must be positive")
    used = float(used_percent)
    if not 0 <= used <= 100:
        raise ValueError("used_percent must be between 0 and 100")
    remaining = (reset - observed).total_seconds() / 60
    if remaining < -1:
        raise ValueError("scheduled reset is in the past")
    if remaining > window_minutes + 1:
        raise ValueError("scheduled reset lies beyond the supplied window")
    expected = 100 * (window_minutes - max(remaining, 0)) / window_minutes
    expected = min(max(expected, 0.0), 100.0)
    delta = used - expected
    if delta > deadband_pp:
        direction = "ahead"
    elif delta < -deadband_pp:
        direction = "behind"
    else:
        direction = "even"
    return PacingResult(
        used_percent=round(used, 3),
        expected_used_percent=round(expected, 3),
        delta_percent_points=round(delta, 3),
        direction=direction,
        remaining_minutes=round(max(remaining, 0.0), 3),
        window_minutes=round(float(window_minutes), 3),
    )


def conditional_reset_probability(
    gaps_days: Sequence[int | float],
    age_days: float,
    horizon_days: float,
    prior_alpha: float = 2.0,
    prior_beta: float = 2.0,
    minimum_eligible: int = 5,
) -> ProbabilityEstimate | None:
    """Estimate a reset within a horizon, conditional on no reset yet.

    The empirical survival estimate uses only historical gaps longer than the
    current age and applies a Beta prior to the resulting Bernoulli sample.
    """
    if age_days < 0:
        raise ValueError("age_days cannot be negative")
    if horizon_days <= 0:
        raise ValueError("horizon_days must be positive")
    if prior_alpha <= 0 or prior_beta <= 0:
        raise ValueError("Beta prior parameters must be positive")
    eligible = [float(gap) for gap in gaps_days if float(gap) > age_days]
    if len(eligible) < minimum_eligible:
        return None
    successes = sum(gap <= age_days + horizon_days for gap in eligible)
    alpha = prior_alpha + successes
    beta = prior_beta + len(eligible) - successes
    probability = alpha / (alpha + beta)
    variance = alpha * beta / ((alpha + beta) ** 2 * (alpha + beta + 1))
    spread_90 = 1.645 * math.sqrt(variance)
    return ProbabilityEstimate(
        probability_percent=round(100 * probability, 3),
        lower_90_percent=round(100 * max(0.0, probability - spread_90), 3),
        upper_90_percent=round(100 * min(1.0, probability + spread_90), 3),
        successes=successes,
        sample_size=len(eligible),
    )


def reset_probability_from_dates(
    hard_reset_dates: Iterable[str | dt.date | dt.datetime],
    observed_at: str | dt.datetime,
    horizon_days: float,
    *,
    include_observed_date: bool = True,
) -> ProbabilityEstimate | None:
    """Build the rolling conditional estimate available at one observation."""
    observed = parse_timestamp(observed_at)
    cutoff = observed.date()
    dates = sorted(
        {
            parse_date(value)
            for value in hard_reset_dates
            if (
                parse_date(value) <= cutoff
                if include_observed_date
                else parse_date(value) < cutoff
            )
        }
    )
    if len(dates) < 6:
        return None
    gaps = [
        (later - earlier).days
        for earlier, later in zip(dates, dates[1:])
        if (later - earlier).days > 0
    ]
    age_days = max(float((cutoff - dates[-1]).days), 0.0)
    return conditional_reset_probability(gaps, age_days, horizon_days)


def reset_opportunistic_target(
    even_used_percent: float,
    reset_probability_percent: float,
    reserve_percent: float = 15.0,
    risk_share: float = 0.5,
) -> TargetResult:
    """Return a hotter target bounded by a tapering reserve ceiling."""
    even = min(max(float(even_used_percent), 0.0), 100.0)
    reserve = float(reserve_percent)
    share = float(risk_share)
    if not 0 <= reserve <= 100:
        raise ValueError("reserve_percent must be between 0 and 100")
    if not 0 <= share <= 1:
        raise ValueError("risk_share must be between 0 and 1")
    remaining_fraction = 1.0 - even / 100.0
    ceiling = 100.0 - reserve * remaining_fraction
    probability = min(max(float(reset_probability_percent) / 100.0, 0.0), 1.0)
    target = even + share * probability * max(ceiling - even, 0.0)
    target = min(max(target, even), ceiling)
    return TargetResult(
        target_used_percent=round(target, 3),
        reserve_ceiling_percent=round(ceiling, 3),
        reserve_percent=round(reserve, 3),
        risk_share=round(share, 4),
    )


def _mapping_value(row: ForecastSnapshot | Mapping[str, Any], name: str) -> Any:
    return getattr(row, name) if isinstance(row, ForecastSnapshot) else row.get(name)


def backtest_forecasts(
    forecasts: Iterable[ForecastSnapshot | Mapping[str, Any]],
    reset_events: Iterable[str | dt.datetime],
    *,
    now: str | dt.datetime | None = None,
    required_samples: int = 12,
    required_positive_outcomes: int = 3,
    maximum_blend_weight: float = 0.25,
) -> BacktestResult:
    """Score matured non-overlapping forecasts against observed reset events."""
    current = parse_timestamp(now) if now is not None else dt.datetime.now(tz=UTC)
    events = sorted(parse_timestamp(value) for value in reset_events)
    candidates: list[tuple[dt.datetime, float, float, int]] = []
    for row in forecasts:
        baseline = _mapping_value(row, "baseline_probability")
        if baseline is None:
            continue
        observed = parse_timestamp(_mapping_value(row, "observed_at"))
        probability = float(_mapping_value(row, "probability"))
        horizon = int(_mapping_value(row, "horizon_hours") or 48)
        if not 0 <= probability <= 1 or not 0 <= float(baseline) <= 1:
            continue
        if horizon <= 0 or observed + dt.timedelta(hours=horizon) > current:
            continue
        candidates.append((observed, probability, float(baseline), horizon))
    candidates.sort(key=lambda row: row[0])

    selected: list[tuple[dt.datetime, float, float, int]] = []
    next_allowed = dt.datetime.min.replace(tzinfo=UTC)
    for row in candidates:
        observed, _, _, horizon = row
        if observed < next_allowed:
            continue
        selected.append(row)
        next_allowed = observed + dt.timedelta(hours=horizon)

    scored: list[tuple[float, float, int]] = []
    for observed, probability, baseline, horizon in selected:
        horizon_end = observed + dt.timedelta(hours=horizon)
        outcome = int(any(observed < event <= horizon_end for event in events))
        scored.append((probability, baseline, outcome))

    sample_size = len(scored)
    positives = sum(outcome for _, _, outcome in scored)
    site_brier = (
        sum((probability - outcome) ** 2 for probability, _, outcome in scored)
        / sample_size
        if sample_size
        else None
    )
    baseline_brier = (
        sum((baseline - outcome) ** 2 for _, baseline, outcome in scored) / sample_size
        if sample_size
        else None
    )
    skill = (
        1 - site_brier / baseline_brier
        if site_brier is not None and baseline_brier is not None and baseline_brier > 0
        else None
    )
    eligible = bool(
        sample_size >= required_samples
        and positives >= required_positive_outcomes
        and skill is not None
        and skill > 0
    )
    confidence = min(sample_size / max(2 * required_samples, 1), 1.0)
    weight = (
        maximum_blend_weight * min(max(float(skill or 0.0), 0.0), 1.0) * confidence
        if eligible
        else 0.0
    )
    if sample_size < required_samples:
        reason = f"collecting {sample_size}/{required_samples} matured forecasts"
    elif positives < required_positive_outcomes:
        reason = f"only {positives}/{required_positive_outcomes} positive outcomes"
    elif skill is None or skill <= 0:
        reason = "no positive Brier skill versus the actuarial baseline"
    else:
        reason = "positive out-of-sample Brier skill"
    return BacktestResult(
        sample_size=sample_size,
        required_samples=required_samples,
        positive_outcomes=positives,
        required_positive_outcomes=required_positive_outcomes,
        site_brier=round(site_brier, 6) if site_brier is not None else None,
        baseline_brier=(
            round(baseline_brier, 6) if baseline_brier is not None else None
        ),
        brier_skill=round(skill, 6) if skill is not None else None,
        eligible=eligible,
        reason=reason,
        blend_weight=round(weight, 6),
    )


def calculate_gauge(
    used_percent: float,
    observed_at: str | dt.datetime,
    scheduled_reset_at: str | dt.datetime,
    hard_reset_dates: Iterable[str | dt.date | dt.datetime],
    *,
    window_minutes: float = 7 * 24 * 60,
    reserve_percent: float = 15.0,
    risk_share: float = 0.5,
    external_forecast: ForecastSnapshot | Mapping[str, Any] | None = None,
    external_backtest: BacktestResult | None = None,
) -> GaugeResult:
    """Calculate pacing, actuarial odds, and a cautiously blended target."""
    observed = parse_timestamp(observed_at)
    scheduled = parse_timestamp(scheduled_reset_at)
    pacing = pace_window(
        used_percent,
        observed,
        scheduled,
        window_minutes=window_minutes,
    )
    dates = sorted(
        {
            parse_date(value)
            for value in hard_reset_dates
            if parse_date(value) <= observed.date()
        }
    )
    if len(dates) < 6:
        raise ValueError("at least six historical hard-reset dates are required")
    gaps = [
        (later - earlier).days
        for earlier, later in zip(dates, dates[1:])
        if (later - earlier).days > 0
    ]
    age_days = max(float((observed.date() - dates[-1]).days), 0.0)
    remaining_days = max((scheduled - observed).total_seconds() / 86400, 0.0)
    scheduled_horizon = min(max(float(math.ceil(remaining_days)), 1.0), 7.0)
    before_scheduled = conditional_reset_probability(gaps, age_days, scheduled_horizon)
    next_seven = conditional_reset_probability(gaps, age_days, 7.0)
    actuarial_48h = conditional_reset_probability(
        gaps, age_days, min(scheduled_horizon, 2.0)
    )
    if before_scheduled is None or next_seven is None or actuarial_48h is None:
        raise ValueError(
            "reset history has fewer than five gaps eligible at the current age"
        )

    final_probability = before_scheduled.probability_percent / 100
    external_probability: float | None = None
    external_scaled: float | None = None
    blended_short: float | None = None
    weight = float(external_backtest.blend_weight) if external_backtest else 0.0
    if external_forecast is not None:
        external_probability = float(_mapping_value(external_forecast, "probability"))
        if not 0 <= external_probability <= 1:
            raise ValueError("external forecast probability must be between 0 and 1")
        short_horizon_days = min(scheduled_horizon, 2.0)
        external_scaled = 1 - (1 - external_probability) ** (short_horizon_days / 2)
        actuarial_short = actuarial_48h.probability_percent / 100
        blended_short = (1 - weight) * actuarial_short + weight * external_scaled
        actuarial_full = before_scheduled.probability_percent / 100
        later_given_no_short = (
            max((actuarial_full - actuarial_short) / (1 - actuarial_short), 0.0)
            if actuarial_short < 1
            else 0.0
        )
        final_probability = blended_short + (1 - blended_short) * later_given_no_short
        final_probability = min(max(final_probability, 0.0), 1.0)

    target = reset_opportunistic_target(
        pacing.expected_used_percent,
        final_probability * 100,
        reserve_percent,
        risk_share,
    )
    return GaugeResult(
        pacing=pacing,
        target=target,
        last_hard_reset=dates[-1].isoformat(),
        days_since_last_hard_reset=age_days,
        scheduled_horizon_days=int(scheduled_horizon),
        actuarial_before_scheduled=before_scheduled,
        before_scheduled_probability_percent=round(final_probability * 100, 3),
        next_seven_days=next_seven,
        actuarial_48h=actuarial_48h,
        external_probability_percent=(
            round(external_probability * 100, 3)
            if external_probability is not None
            else None
        ),
        external_scaled_probability_percent=(
            round(external_scaled * 100, 3) if external_scaled is not None else None
        ),
        external_blend_weight_percent=round(weight * 100, 3),
        external_blended_48h_probability_percent=(
            round(blended_short * 100, 3) if blended_short is not None else None
        ),
        hard_reset_days=len(dates),
        gap_count=len(gaps),
    )
