# NKR calendar

The calendar is published at https://i-0.nl/tools/nkr_cal.html. The Pages
workflow refreshes all three NKR feeds daily at 03:17 UTC, preserves the event
cache, and rebuilds and deploys the site. It can also be run manually from the
Actions tab. If a feed fails, the workflow fails without publishing a partial
update.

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

On narrow screens the calendar uses a smaller, readable grid. The current week
is highlighted using the viewer's local date when its year is selected; the
52-week print layout remains unchanged.
