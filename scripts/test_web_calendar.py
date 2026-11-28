import contextlib
import io
import shutil
import subprocess
import tempfile
import textwrap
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
    def test_workflow_calendar_failures_do_not_block_site_build(self):
        workflow = (Path(__file__).resolve().parent.parent / ".github/workflows/pages.yml").read_text()
        step = workflow.split("      - name: Update calendar\n        run: |\n", 1)[1]
        step = textwrap.dedent(step.split("      - name: Save updated calendar cache", 1)[0])
        for cache_status, strict_status in ((0, 0), (0, 1), (1, 0), (1, 1)):
            with self.subTest(cache=cache_status, strict=strict_status):
                with tempfile.TemporaryDirectory() as directory:
                    script = f"""
                    python() {{
                      echo "$*" >> calls
                      if [[ "$*" == *--no-sync* ]]; then
                        status={cache_status}
                      else
                        status={strict_status}
                      fi
                      if [[ "$status" == 0 ]]; then
                        mkdir -p tools
                        echo generated > tools/nkr_cal.html
                      fi
                      return "$status"
                    }}
                    git() {{ echo "$*" >> git-calls; }}
                    {step}
                    echo "site build continues"
                    """
                    result = subprocess.run(
                        ["bash", "-e", "-c", script], cwd=directory,
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("site build continues", result.stdout)
                    calls = (Path(directory) / "calls").read_text()
                    self.assertLess(calls.index("--no-sync"), calls.index("--require-all-feeds"))
                    self.assertEqual((Path(directory) / "git-calls").exists(), bool(strict_status))
                    self.assertEqual(
                        (Path(directory) / "tools/nkr_cal.html").exists(),
                        not (cache_status and strict_status),
                    )

    def test_toml_round_trip_preserves_event_fields(self):
        categories = {"custom.category": {"label": 'A "label"', "color": "#fff"}}
        events = [{"summary": "New\nEvent", "disciplines": ["iaido", "jodo"], "sample": True}]
        last_synced_at = "2026-11-28T14:50:51+00:00"
        self.assertEqual(
            load_toml_text(dump_events_toml(categories, events, last_synced_at)),
            {"categories": categories, "events": events, "last_synced_at": last_synced_at},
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
            synced_at = load_toml_text(cache.read_text(encoding="utf-8"))["last_synced_at"]
            self.assertEqual(calendar.load_last_synced_at(cache).isoformat(), synced_at)
            html = output.read_text(encoding="utf-8")
            self.assertIn("Existing", html)
            self.assertIn("New event", html)

    def test_strict_sync_failure_can_render_unchanged_cache(self):
        for responses in ([FEED, OSError("offline")], ["<html>Unavailable</html>"] * 2):
            with self.subTest(responses=responses), tempfile.TemporaryDirectory() as directory:
                cache = Path(directory) / "events.toml"
                output = Path(directory) / "calendar.html"
                last_synced_at = "2026-11-28T14:50:51+00:00"
                original = dump_events_toml(
                    {}, [{"summary": "Existing", "start_date": "2026-01-01"}],
                    last_synced_at,
                )
                cache.write_text(original, encoding="utf-8")
                args = ["--cache", str(cache), "--output", str(output)]
                with patch.object(calendar, "fetch_feed_text", side_effect=responses):
                    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                        result = calendar.main(args + [
                            "--feeds", "https://example.com/one", "https://example.com/two",
                            "--require-all-feeds",
                        ])
                        self.assertEqual(result, 1)
                        self.assertEqual(cache.read_text(encoding="utf-8"), original)
                        self.assertFalse(output.exists())
                        self.assertEqual(calendar.main(args + ["--no-sync"]), 0)
                self.assertEqual(cache.read_text(encoding="utf-8"), original)
                self.assertIn("Existing", output.read_text(encoding="utf-8"))
                self.assertIn(last_synced_at, output.read_text(encoding="utf-8"))
                self.assertNotIn("New event", output.read_text(encoding="utf-8"))

    def test_partial_sync_keeps_previous_last_synced_at(self):
        last_synced_at = "2026-11-28T14:50:51+00:00"
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "events.toml"
            cache.write_text(
                dump_events_toml(
                    {}, [{"summary": "Existing", "start_date": "2026-01-01"}],
                    last_synced_at,
                ),
                encoding="utf-8",
            )
            with patch.object(calendar, "fetch_feed_text", side_effect=[FEED, OSError("offline")]):
                success, feeds_ok, _, _ = calendar.sync_webcal_cache(
                    cache,
                    [("one", "https://example.com/one"), ("two", "https://example.com/two")],
                )
            self.assertTrue(success)
            self.assertEqual(feeds_ok, 1)
            self.assertEqual(load_toml_text(cache.read_text())["last_synced_at"], last_synced_at)

    def test_cache_fallback_fails_without_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "calendar.html"
            with contextlib.redirect_stderr(io.StringIO()):
                result = calendar.main([
                    "--cache", str(Path(directory) / "missing.toml"),
                    "--output", str(output), "--no-sync",
                ])
            self.assertEqual(result, 1)
            self.assertFalse(output.exists())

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


class CalendarRenderingTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to test calendar JavaScript")
    def test_current_week_and_year_boundaries(self):
        template = calendar._COMBINED_WEB_HTML_TEMPLATE
        locales = template.split("      const LOCALES = ", 1)[1].split(
            "\n\n      const nowYear", 1
        )[0]
        date_helpers = template.split("      function parseIsoDate", 1)[1].split(
            "      function formatEventDateRange", 1
        )[0]
        build_weeks = template.split("      function buildYearWeeks", 1)[1].split(
            "      function renderToolbarText", 1
        )[0]
        script = f"""
        const assert = require("node:assert/strict");
        const LOCALES = {locales}
        function parseIsoDate{date_helpers}
        function buildYearWeeks{build_weeks}
        for (const [year, today, expected, range] of [
          [2026, "2026-11-28", "W48", "23–29 Nov"],
          [2026, "2026-12-31", "W52", "21–31 Dec"],
          [2027, "2027-01-01", "W01", "1–10 Jan"],
          [2026, "2027-01-01", null, null],
        ]) {{
          const current = buildYearWeeks(year, [], "en", today).filter(w => w.isCurrent);
          assert.equal(current.length, expected ? 1 : 0);
          if (expected) {{
            assert.equal(current[0].code, expected);
            assert.equal(current[0].rangeLabel, range);
          }}
        }}
        const events = [
          {{start_date: "2026-12-31", end_date: "2027-01-02", summary: "New year"}}
        ];
        const feed = buildFeedWeeks([2026, 2028], events, "en", "2027-01-01");
        const current = feed.filter(w => w.isCurrent);
        assert.equal(current.length, 1);
        assert.equal(current[0].code, "2026 · W53");
        assert.equal(current[0].rangeLabel, "28 Dec 26–3 Jan 27");
        assert.equal(current[0].events.length, 1);
        assert.equal(feed.filter(w => w.events.length).length, 1);
        for (let i = 1; i < feed.length; i++) {{
          assert.equal(feed[i].start, toIsoDate(addDaysUtc(parseIsoDate(feed[i - 1].start), 7)));
        }}
        """
        subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


if __name__ == "__main__":
    unittest.main()
