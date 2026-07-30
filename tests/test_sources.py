import datetime as dt
import unittest

from codex_fuel.calculations import UTC
from codex_fuel.sources import (
    parse_external_forecast,
    parse_reset_calendar,
)


class ResetCalendarTests(unittest.TestCase):
    def test_classifies_hard_banked_and_combined_without_retaining_text(self):
        page = """
        <a class="cg-cell" data-date="2026-07-01" data-count="1"
           data-snippet="We have reset usage limits for all Codex users"></a>
        <a class="cg-cell extra" data-date="2026-07-02" data-count="1"
           data-snippet="We added a banked reset to everyone"></a>
        <a class="cg-cell" data-date="2026-07-03" data-count="2"
           data-snippet="A full reset and one additional reset into your bank"></a>
        """
        rows = parse_reset_calendar(page)
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[0].hard_reset)
        self.assertFalse(rows[0].banked_reset)
        self.assertFalse(rows[1].hard_reset)
        self.assertTrue(rows[1].banked_reset)
        self.assertTrue(rows[2].hard_reset)
        self.assertTrue(rows[2].banked_reset)
        self.assertEqual(rows[2].event_count, 2)
        self.assertNotIn("snippet", rows[0].__dict__)


class ExternalForecastTests(unittest.TestCase):
    def test_extracts_only_numeric_signal_and_reset_times(self):
        payload = {
            "fetchedAt": "2026-07-30T12:00:00Z",
            "incidents": [{"body": "must not be retained"}],
            "forecast": {
                "score": 38,
                "resetAnnounced": False,
                "latestResetAt": "2026-07-29T04:00:00Z",
                "breakdown": [
                    {"label": "baseline", "points": 12},
                    {"label": "other", "points": 26},
                ],
            },
            "resetEvents": [
                {
                    "pubDate": "2026-07-29T04:00:00Z",
                    "effectiveAt": None,
                    "persistedResetStatus": "completed",
                    "tweetAssessment": {
                        "category": "reset_announced",
                        "reason": "must not be retained",
                    },
                }
            ],
            "history": [{"details": "must not be retained"}],
        }
        result = parse_external_forecast(
            payload,
            now=dt.datetime(2026, 7, 30, 12, 5, tzinfo=UTC),
        )
        self.assertEqual(result.probability, 0.38)
        self.assertEqual(result.horizon_hours, 48)
        self.assertEqual(
            result.reset_events,
            (dt.datetime(2026, 7, 29, 4, tzinfo=UTC),),
        )
        rendered = repr(result)
        self.assertNotIn("must not be retained", rendered)
        self.assertNotIn("incidents", rendered)
        self.assertNotIn("history", rendered)

    def test_rejects_stale_forecast(self):
        with self.assertRaisesRegex(RuntimeError, "stale"):
            parse_external_forecast(
                {
                    "fetchedAt": "2026-07-01T00:00:00Z",
                    "forecast": {"score": 10},
                },
                now="2026-07-30T00:00:00Z",
            )


if __name__ == "__main__":
    unittest.main()
