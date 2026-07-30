import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_fuel.calculations import UTC
from codex_fuel.sources import PublicForecast, ResetDay
from codex_fuel.state import (
    empty_state,
    forecast_snapshots,
    hard_reset_dates,
    load_state,
    refresh_public_state,
    save_state,
)


class StateTests(unittest.TestCase):
    RESET_DAYS = [
        ResetDay(f"2026-0{month}-{day:02d}", True, False, 1)
        for month, day in [
            (5, 1),
            (5, 7),
            (5, 15),
            (5, 22),
            (5, 28),
            (6, 4),
            (6, 12),
            (6, 18),
            (6, 27),
            (6, 29),
            (6, 30),
            (7, 9),
            (7, 14),
            (7, 21),
            (7, 25),
            (7, 28),
            (7, 29),
        ]
    ]

    @patch("codex_fuel.state.fetch_external_forecast")
    @patch("codex_fuel.state.fetch_reset_calendar")
    def test_refresh_persists_public_numbers_only(self, calendar_fetch, forecast_fetch):
        calendar_fetch.return_value = self.RESET_DAYS
        forecast_fetch.return_value = PublicForecast(
            observed_at=dt.datetime(2026, 7, 30, 12, tzinfo=UTC),
            probability=0.38,
            horizon_hours=48,
            reset_announced=False,
            latest_reset_at=dt.datetime(2026, 7, 29, 4, tzinfo=UTC),
            reset_events=(dt.datetime(2026, 7, 29, 4, tzinfo=UTC),),
            breakdown=({"label": "baseline", "points": 12},),
        )
        state, messages = refresh_public_state(
            empty_state(),
            now="2026-07-30T12:05:00Z",
            force=True,
        )
        self.assertEqual(len(hard_reset_dates(state)), len(self.RESET_DAYS))
        self.assertEqual(len(forecast_snapshots(state)), 1)
        self.assertTrue(any("38%" in message for message in messages))
        serialized = json.dumps(state)
        self.assertNotIn("cookie", serialized.lower())
        self.assertNotIn("usage_percent", serialized)

    def test_atomic_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            state = empty_state()
            state["reset_events"] = ["2026-07-29T04:00:00Z"]
            save_state(path, state)
            loaded = load_state(path)
            self.assertEqual(loaded["schema_version"], 1)
            self.assertEqual(loaded["reset_events"], state["reset_events"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
