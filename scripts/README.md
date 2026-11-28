# NKR calendar

The calendar is published at https://i-0.nl/tools/nkr_cal.html. Generate it
locally and commit both the HTML and event cache; the Pages workflow deploys
the committed site on pushes to `master` or when run from the Actions tab.
The workflow does not fetch calendar feeds or regenerate the calendar.

After committing and pushing these files to `master`, set **Settings > Pages >
Build and deployment > Source** to **GitHub Actions**. The workflow needs
permission to read repository contents and deploy Pages.

For a local refresh, install Python dependencies with
`python -m pip install -r scripts/requirements.txt` and run:

```sh
python scripts/generate_web_calendar.py --cache scripts/web_events.toml --output tools/nkr_cal.html --require-all-feeds
```

Commit and push `scripts/web_events.toml` and `tools/nkr_cal.html` together.
If any feed fails, the strict command leaves both files unchanged. The calendar
displays the timestamp of the last successful full-feed sync.

Add `--no-sync` instead of `--require-all-feeds` to generate from the existing
cache without fetching feeds.

On mobile, a continuous weekly feed covers the available years and opens at the
current week, highlighted using the viewer's local date. If today is outside the
available years, the feed opens at the nearest end. Desktop and print retain
the selected year's 52-week overview.
