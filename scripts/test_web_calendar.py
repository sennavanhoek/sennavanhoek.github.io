import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import generate_web_calendar as calendar
from toml_utils import dump_events_toml, load_toml_text


FEED = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:new-event
DTSTART;VALUE=DATE:20270101
SUMMARY:New event
END:VEVENT
END:VCALENDAR
"""


class CalendarSyncTests(unittest.TestCase):
    def test_toml_round_trip_preserves_event_fields(self):
        categories = {"custom.category": {"label": 'A "label"', "color": "#fff"}}
        events = [{"summary": "New\nEvent", "disciplines": ["iaido", "jodo"], "sample": True}]
        self.assertEqual(
            load_toml_text(dump_events_toml(categories, events)),
            {"categories": categories, "events": events},
        )

    def test_required_feeds_do_not_publish_partial_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "events.toml"
            output = Path(directory) / "calendar.html"
            original = dump_events_toml({}, [{"summary": "Existing", "start_date": "2026-01-01"}])
            cache.write_text(original, encoding="utf-8")
            output.write_text("existing output", encoding="utf-8")
            with patch.object(calendar, "fetch_feed_text", side_effect=[FEED, OSError("offline")]):
                with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    result = calendar.main([
                        "--cache", str(cache), "--output", str(output),
                        "--feeds", "https://example.com/one", "https://example.com/two",
                        "--require-all-feeds",
                    ])
            self.assertEqual(result, 1)
            self.assertEqual(cache.read_text(encoding="utf-8"), original)
            self.assertEqual(output.read_text(encoding="utf-8"), "existing output")

    def test_successful_sync_preserves_existing_and_renders_new_events(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "events.toml"
            output = Path(directory) / "calendar.html"
            cache.write_text(
                dump_events_toml({}, [{"summary": "Existing", "start_date": "2026-01-01"}]),
                encoding="utf-8",
            )
            with patch.object(calendar, "fetch_feed_text", return_value=FEED):
                with contextlib.redirect_stdout(io.StringIO()):
                    result = calendar.main([
                        "--cache", str(cache), "--output", str(output),
                        "--feeds", "https://example.com/one", "--require-all-feeds",
                    ])
            self.assertEqual(result, 0)
            events = load_toml_text(cache.read_text(encoding="utf-8"))["events"]
            self.assertEqual({event["summary"] for event in events}, {"Existing", "New event"})
            html = output.read_text(encoding="utf-8")
            self.assertIn("Existing", html)
            self.assertIn("New event", html)

    def test_invalid_feed_is_not_treated_as_a_successful_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "events.toml"
            original = dump_events_toml({}, [{"summary": "Existing", "start_date": "2026-01-01"}])
            cache.write_text(original, encoding="utf-8")
            with patch.object(calendar, "fetch_feed_text", return_value="<html>Unavailable</html>"):
                with contextlib.redirect_stderr(io.StringIO()):
                    success, _, _, _ = calendar.sync_webcal_cache(
                        cache, [("feed", "https://example.com/feed")], require_all=True
                    )
            self.assertFalse(success)
            self.assertEqual(cache.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
