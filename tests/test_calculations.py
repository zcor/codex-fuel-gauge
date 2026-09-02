import datetime as dt
import unittest

from codex_fuel.calculations import (
    ForecastSnapshot,
    UTC,
    backtest_forecasts,
    calculate_gauge,
    conditional_reset_probability,
    parse_reset_label,
    pace_window,
    reset_opportunistic_target,
)


class PacingTests(unittest.TestCase):
    def test_parses_timezone_qualified_time_only_reset(self):
        self.assertEqual(
            parse_reset_label(
                "Resets 6:49am (America/Los_Angeles)",
                "2026-09-02T09:44:00Z",
            ),
            dt.datetime(2026, 9, 2, 13, 49, tzinfo=UTC),
        )

    def test_parses_timezone_qualified_month_day_reset(self):
        self.assertEqual(
            parse_reset_label(
                "Resets Sep 6 at 10:59am (America/Los_Angeles)",
                "2026-09-02T09:44:00Z",
            ),
            dt.datetime(2026, 9, 6, 17, 59, tzinfo=UTC),
        )

    def test_parses_relative_and_weekday_resets(self):
        observed = "2026-09-02T09:44:00Z"
        self.assertEqual(
            parse_reset_label("Resets in 1 hr 2 min", observed),
            dt.datetime(2026, 9, 2, 10, 46, tzinfo=UTC),
        )
        self.assertEqual(
            parse_reset_label(
                "Resets Sun 11:00 AM",
                observed,
                default_timezone="America/Los_Angeles",
            ),
            dt.datetime(2026, 9, 6, 18, 0, tzinfo=UTC),
        )

    def test_rejects_ambiguous_absolute_reset(self):
        with self.assertRaisesRegex(ValueError, "timezone"):
            parse_reset_label("Resets Sun 11:00 AM", "2026-09-02T09:44:00Z")

    def test_one_day_into_weekly_window(self):
        observed = dt.datetime(2026, 7, 2, tzinfo=UTC)
        reset = dt.datetime(2026, 7, 8, tzinfo=UTC)
        result = pace_window(10, observed, reset)
        self.assertAlmostEqual(result.expected_used_percent, 14.286, places=3)
        self.assertAlmostEqual(result.delta_percent_points, -4.286, places=3)
        self.assertEqual(result.direction, "behind")

    def test_rejects_naive_timestamps(self):
        with self.assertRaisesRegex(ValueError, "offset"):
            pace_window(
                10,
                "2026-07-02T00:00:00",
                "2026-07-08T00:00:00Z",
            )

    def test_rejects_reset_beyond_window(self):
        with self.assertRaisesRegex(ValueError, "beyond"):
            pace_window(
                10,
                "2026-07-01T00:00:00Z",
                "2026-07-10T00:00:00Z",
            )


class ProbabilityTests(unittest.TestCase):
    def test_conditional_estimate_uses_only_surviving_gaps(self):
        result = conditional_reset_probability(
            [1, 2, 3, 4, 5, 6, 7, 8],
            age_days=2,
            horizon_days=3,
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.sample_size, 6)
        self.assertEqual(result.successes, 3)
        self.assertEqual(result.probability_percent, 50.0)

    def test_small_surviving_sample_returns_none(self):
        self.assertIsNone(
            conditional_reset_probability(
                [1, 2, 3, 4, 5],
                age_days=2,
                horizon_days=2,
            )
        )

    def test_opportunistic_target_is_hotter_but_bounded(self):
        result = reset_opportunistic_target(
            even_used_percent=20,
            reset_probability_percent=80,
            reserve_percent=15,
            risk_share=0.5,
        )
        self.assertGreater(result.target_used_percent, 20)
        self.assertLessEqual(result.target_used_percent, result.reserve_ceiling_percent)
        self.assertAlmostEqual(result.reserve_ceiling_percent, 88)


class BacktestTests(unittest.TestCase):
    def _cohort(self, *, accurate: bool):
        base = dt.datetime(2026, 1, 1, tzinfo=UTC)
        positive_indices = {1, 5, 9}
        snapshots = []
        events = []
        for index in range(12):
            observed = base + dt.timedelta(hours=49 * index)
            positive = index in positive_indices
            probability = 0.9 if positive == accurate else 0.1
            if not positive:
                probability = 0.1 if accurate else 0.9
            snapshots.append(
                ForecastSnapshot(
                    observed_at=observed,
                    probability=probability,
                    baseline_probability=0.25,
                )
            )
            if positive:
                events.append(observed + dt.timedelta(hours=24))
        now = base + dt.timedelta(hours=49 * 12 + 48)
        return snapshots, events, now

    def test_skilled_forecast_earns_thin_weight(self):
        snapshots, events, now = self._cohort(accurate=True)
        result = backtest_forecasts(snapshots, events, now=now)
        self.assertTrue(result.eligible)
        self.assertGreater(result.brier_skill or 0, 0)
        self.assertGreater(result.blend_weight, 0)
        self.assertLessEqual(result.blend_weight, 0.25)

    def test_bad_forecast_stays_at_zero_weight(self):
        snapshots, events, now = self._cohort(accurate=False)
        result = backtest_forecasts(snapshots, events, now=now)
        self.assertFalse(result.eligible)
        self.assertEqual(result.blend_weight, 0)
        self.assertIn("no positive Brier skill", result.reason)

    def test_immature_forecasts_do_not_score(self):
        now = dt.datetime(2026, 7, 30, tzinfo=UTC)
        result = backtest_forecasts(
            [
                ForecastSnapshot(
                    observed_at=now - dt.timedelta(hours=12),
                    probability=0.5,
                    baseline_probability=0.4,
                )
            ],
            [],
            now=now,
        )
        self.assertEqual(result.sample_size, 0)
        self.assertEqual(result.blend_weight, 0)


class GaugeTests(unittest.TestCase):
    DATES = [
        "2026-05-01",
        "2026-05-07",
        "2026-05-15",
        "2026-05-22",
        "2026-05-28",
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
    ]

    def test_gauge_target_is_to_right_of_even_pace(self):
        result = calculate_gauge(
            used_percent=14,
            observed_at="2026-07-30T19:00:00Z",
            scheduled_reset_at="2026-08-05T08:45:00Z",
            hard_reset_dates=self.DATES,
        )
        self.assertGreaterEqual(
            result.target.target_used_percent,
            result.pacing.expected_used_percent,
        )
        self.assertLessEqual(
            result.target.target_used_percent,
            result.target.reserve_ceiling_percent,
        )
        self.assertEqual(result.last_hard_reset, "2026-07-29")

    def test_unproven_external_signal_does_not_change_probability(self):
        observed = dt.datetime(2026, 7, 30, 19, tzinfo=UTC)
        external = ForecastSnapshot(
            observed_at=observed,
            probability=0.99,
            baseline_probability=0.2,
        )
        gate = backtest_forecasts([], [], now=observed)
        result = calculate_gauge(
            used_percent=14,
            observed_at=observed,
            scheduled_reset_at="2026-08-05T08:45:00Z",
            hard_reset_dates=self.DATES,
            external_forecast=external,
            external_backtest=gate,
        )
        self.assertEqual(result.external_blend_weight_percent, 0)
        self.assertEqual(
            result.before_scheduled_probability_percent,
            result.actuarial_before_scheduled.probability_percent,
        )


if __name__ == "__main__":
    unittest.main()
