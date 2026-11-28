# NKR calendar

The calendar is published at https://i-0.nl/tools/nkr_cal.html. The Pages
workflow refreshes all three NKR feeds daily at 03:17 UTC, preserves the event
cache in the repository, and rebuilds and deploys the site. The generated HTML
is ignored by Git and created during each build. The workflow can also be run
manually from the Actions tab. If a feed fails, the workflow warns and builds
the calendar from the existing cache without publishing a partial update. If
calendar generation also fails from the cache, the site is deployed without
the calendar page and the cache is not updated.

After committing and pushing these files to `master`, set **Settings > Pages >
Build and deployment > Source** to **GitHub Actions**. The workflow needs
permission to write repository contents and deploy Pages. Scheduled workflows
may be delayed by GitHub, and can be disabled after prolonged repository
inactivity.

For a local refresh, install Python dependencies with
`python -m pip install -r scripts/requirements.txt` and run:

```sh
python scripts/generate_web_calendar.py --cache scripts/web_events.toml --output tools/nkr_cal.html --require-all-feeds
```

Add `--no-sync` instead of `--require-all-feeds` to generate from the existing
cache without fetching feeds.

On mobile, a continuous weekly feed covers the available years and opens at the
current week, highlighted using the viewer's local date. If today is outside the
available years, the feed opens at the nearest end. Desktop and print retain
the selected year's 52-week overview.
