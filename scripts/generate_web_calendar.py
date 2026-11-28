#!/usr/bin/env python3
"""Generate a standalone static combined NKR HTML calendar (`nkr_cal.html`).

Fetches live NKR webcal:// feeds (`jodo`, `iaido`, `kendo`), merges new and
updated events non-destructively into a dedicated `web_events.toml` cache so
past events are preserved without touching `events.toml`, and embeds them into a
self-contained HTML page with discipline filters, dynamic year switching, EN/NL
localization, print support, and a dynamic "Last synced" timestamp indicator.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from ics_to_toml import (
    DEFAULT_FEED_URLS,
    deduplicate_ics_events,
    fetch_feed_text,
    merge_with_existing,
    parse_ics_text,
    unwrap_ical_url,
)
from toml_utils import dump_events_toml, load_toml_text

DEFAULT_CATEGORIES: dict[str, dict[str, str]] = {
    "iaido": {"label": "Iaido", "color": "#2563eb"},
    "jodo": {"label": "Jodo", "color": "#15803d"},
    "joint": {"label": "Iaido & Jodo", "color": "#7c3aed"},
    "kendo": {"label": "Kendo", "color": "#b91c1c"},
    "other": {"label": "Other", "color": "#64748b"},
}

_CATEGORY_SORT_ORDER: dict[str, int] = {
    "jodo": 0,
    "joint": 1,
    "iaido": 2,
    "kendo": 3,
    "other": 4,
}


@dataclass(frozen=True)
class WebCalendarEvent:
    """Normalized calendar event record embedded into the static web page."""

    summary: str
    start_date: datetime.date
    end_date: datetime.date
    category: str
    disciplines: tuple[str, ...]
    url: str = ""
    location: str = ""


def load_web_calendar_data(
    toml_path: Path,
) -> tuple[dict[str, dict[str, str]], list[WebCalendarEvent]]:
    """Load and normalize category metadata and sorted events from a TOML store."""
    raw = load_toml_text(toml_path.read_text(encoding="utf-8"))

    categories: dict[str, dict[str, str]] = {}
    raw_cats = raw.get("categories", {})
    if isinstance(raw_cats, dict):
        for key, val in raw_cats.items():
            if isinstance(val, dict):
                categories[str(key)] = {
                    "label": str(val.get("label", str(key).title())),
                    "color": str(val.get("color", "#64748b")),
                }
    if not categories:
        categories = {k: dict(v) for k, v in DEFAULT_CATEGORIES.items()}

    events: list[WebCalendarEvent] = []
    for item in raw.get("events", []):
        if not isinstance(item, dict):
            continue
        start_raw = str(item.get("start_date", "")).strip()
        if not start_raw:
            continue
        start_dt = datetime.date.fromisoformat(start_raw[:10])
        end_raw = str(item.get("end_date", "")).strip()
        end_dt = datetime.date.fromisoformat(end_raw[:10]) if end_raw else start_dt
        if end_dt < start_dt:
            end_dt = start_dt

        cat_key = str(item.get("category", "other")).strip() or "other"
        raw_disciplines = item.get("disciplines")
        if isinstance(raw_disciplines, list) and raw_disciplines:
            disciplines = tuple(
                str(d).strip().lower() for d in raw_disciplines if str(d).strip()
            )
        elif isinstance(raw_disciplines, str) and raw_disciplines.strip():
            disciplines = (raw_disciplines.strip().lower(),)
        else:
            disciplines = (cat_key.lower(),)

        events.append(
            WebCalendarEvent(
                summary=str(item.get("summary", "Untitled Event")).strip(),
                start_date=start_dt,
                end_date=end_dt,
                category=cat_key,
                disciplines=disciplines,
                url=str(item.get("url", "")).strip(),
                location=str(item.get("location", "")).strip(),
            )
        )

    events.sort(
        key=lambda e: (
            e.start_date,
            e.end_date,
            _CATEGORY_SORT_ORDER.get(e.category.lower(), 5),
            e.summary.lower(),
        )
    )
    return categories, events


def collect_event_years(events: list[WebCalendarEvent]) -> list[int]:
    """Return sorted unique calendar years spanned by `events`."""
    years: set[int] = set()
    for ev in events:
        years.update(range(ev.start_date.year, ev.end_date.year + 1))
    return sorted(years)


_COMBINED_WEB_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>NKR Calendar</title>
  <style>
    @import url("https://fonts.googleapis.com/css2?family=Ubuntu:wght@400;500;700&display=swap");
    @page {
      size: A4 landscape;
      margin: 7mm;
    }
    :root {
      --paper: #ffffff;
      --backdrop: #f5f5f4;
      --ink: #1c1917;
      --muted: #78716c;
      --border: #e5e4de;
      --month-border: #a8a29e;
      --pill-bg: #f1f0ec;
      --empty-bg: #fcfcfb;
      --accent: #1c1917;
    }
    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }
    body {
      font-family: "Ubuntu", -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Helvetica, Arial, sans-serif;
      background: var(--backdrop);
      color: var(--ink);
      -webkit-font-smoothing: antialiased;
      padding: 16px 18px 22px;
    }

    /* Toolbar (hidden when printing) */
    .toolbar-shell {
      max-width: 1360px;
      margin: 0 auto 12px;
      background: var(--paper);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 10px 14px;
      box-shadow: 0 1px 3px rgba(28, 25, 23, 0.04);
    }
    .toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px 16px;
    }
    .toolbar-group {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
    }
    .discipline-checks {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 12px;
      padding: 5px 10px;
      border: 1px solid var(--border);
      border-radius: 4px;
      background: #fafaf9;
    }
    .check-label {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 12px;
      font-weight: 500;
      cursor: pointer;
      user-select: none;
    }
    .check-label input[type="checkbox"] {
      accent-color: var(--chk-color, var(--ink));
      width: 13px;
      height: 13px;
      cursor: pointer;
    }
    .check-dot {
      width: 8px;
      height: 8px;
      border-radius: 2px;
      flex-shrink: 0;
    }
    .year-select {
      font-family: inherit;
      font-size: 12px;
      font-weight: 500;
      padding: 6px 8px;
      border-radius: 4px;
      border: 1px solid #d6d3cd;
      background: var(--paper);
      color: var(--ink);
      font-variant-numeric: tabular-nums;
      cursor: pointer;
    }
    .lang-toggle {
      display: inline-flex;
      border: 1px solid #d6d3cd;
      border-radius: 4px;
      overflow: hidden;
      background: #fafaf9;
    }
    .lang-btn {
      font-family: inherit;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.04em;
      padding: 6px 9px;
      border: none;
      background: transparent;
      color: var(--muted);
      cursor: pointer;
    }
    .lang-btn.is-active {
      background: var(--ink);
      color: #ffffff;
    }
    .sync-status {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 10px;
      border: 1px solid var(--border);
      border-radius: 4px;
      background: #fafaf9;
      font-size: 11.5px;
      font-weight: 500;
      color: #44403c;
      font-variant-numeric: tabular-nums;
    }

    /* Minimalist 52-Week Calendar Sheet */
    .sheet-scroll {
      width: 100%;
      overflow-x: auto;
    }
    .sheet {
      width: 100%;
      max-width: 1360px;
      min-width: 1060px;
      margin: 0 auto;
      background: var(--paper);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 16px 18px 18px;
      box-shadow: 0 1px 3px rgba(28, 25, 23, 0.04);
    }
    .page-header {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 16px;
      padding-bottom: 10px;
      margin-bottom: 10px;
      border-bottom: 1px solid var(--border);
    }
    .title-group {
      display: flex;
      align-items: baseline;
      gap: 10px;
    }
    .title-year {
      font-size: 22px;
      font-weight: 700;
      letter-spacing: -0.025em;
      line-height: 1;
      font-variant-numeric: tabular-nums;
    }
    .feed-years {
      display: none;
    }
    .title-sub {
      font-size: 11px;
      font-weight: 500;
      letter-spacing: 0.14em;
      text-transform: uppercase;
      color: var(--muted);
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 14px;
      font-size: 11px;
      color: #44403c;
    }
    .legend-item {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-weight: 500;
    }
    .legend-dot {
      width: 8px;
      height: 8px;
      border-radius: 2px;
      flex-shrink: 0;
    }
    .weeks-grid {
      display: grid;
      grid-template-columns: repeat(13, minmax(0, 1fr));
      grid-template-rows: repeat(4, minmax(144px, 1fr));
      gap: 5px;
    }
    .weeks-feed {
      display: none;
    }
    .week-card {
      display: flex;
      flex-direction: column;
      background: var(--paper);
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 6px 6px 5px;
      min-width: 0;
    }
    .week-card.is-empty {
      background: var(--empty-bg);
    }
    .week-card.month-start {
      border-top: 2px solid var(--month-border);
      padding-top: 5px;
    }
    .week-card.is-current {
      border-color: #1d4ed8;
      box-shadow: inset 0 0 0 1px #1d4ed8;
      background: #eff6ff;
    }
    .current-week-label {
      font-size: 8.5px;
      font-weight: 700;
      color: #1d4ed8;
    }
    .week-header {
      padding-bottom: 4px;
      margin-bottom: 4px;
      border-bottom: 1px solid #f0efeb;
    }
    .week-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 3px;
      margin-bottom: 1px;
    }
    .week-num {
      font-size: 10.5px;
      font-weight: 700;
      letter-spacing: 0.01em;
      font-variant-numeric: tabular-nums;
      color: var(--ink);
    }
    .month-badge {
      font-size: 8.5px;
      font-weight: 700;
      letter-spacing: 0.06em;
      padding: 1px 4px;
      border-radius: 2px;
      background: var(--pill-bg);
      color: #292524;
      line-height: 1.25;
    }
    .week-range {
      font-size: 8.5px;
      color: var(--muted);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .week-events {
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
    }
    .event {
      display: flex;
      flex-direction: column;
      gap: 1px;
      padding: 3px 4px 3px 5px;
      border-left: 2.5px solid var(--ev-color);
      background: var(--ev-tint);
      border-radius: 2px;
      text-decoration: none;
      color: inherit;
      min-width: 0;
    }
    .event.is-link:hover {
      background: var(--ev-hover);
    }
    .event.is-link:hover .ev-title {
      text-decoration: underline;
      text-decoration-thickness: 1px;
      text-underline-offset: 1.5px;
    }
    .ev-date {
      font-size: 8.5px;
      font-weight: 700;
      color: var(--ev-color);
      font-variant-numeric: tabular-nums;
      line-height: 1.15;
    }
    .ev-title {
      font-size: 9px;
      line-height: 1.25;
      color: var(--ink);
      overflow-wrap: break-word;
      word-break: break-word;
    }

    @media screen and (max-width: 1100px) {
      .sheet {
        min-width: 0;
      }
      .weeks-grid {
        grid-template-columns: repeat(3, minmax(0, 1fr));
        grid-template-rows: none;
        gap: 8px;
      }
    }
    @media screen and (max-width: 768px) {
      body {
        padding: 10px;
      }
      .toolbar-shell {
        position: sticky;
        top: 0;
        z-index: 1;
      }
      .year-select {
        display: none;
      }
      .title-year {
        display: none;
      }
      .feed-years {
        display: block;
        font-size: 22px;
        font-weight: 700;
        font-variant-numeric: tabular-nums;
      }
      .sheet {
        min-width: 0;
        padding: 14px;
      }
      .page-header {
        flex-wrap: wrap;
      }
      .weeks-grid {
        display: none;
      }
      .weeks-feed {
        display: grid;
        grid-template-columns: minmax(0, 1fr);
        gap: 8px;
      }
      .week-card {
        padding: 10px;
      }
      .week-card.month-start {
        padding-top: 9px;
      }
      .week-num, .week-range, .current-week-label, .ev-date, .ev-title {
        font-size: 12px;
      }
      .month-badge {
        font-size: 11px;
      }
      .event {
        padding: 6px;
      }
      .sync-status {
        overflow-wrap: anywhere;
      }
    }
    @media print {
      html, body {
        background: #ffffff;
        padding: 0;
        margin: 0;
        width: 100%;
        height: 100%;
        -webkit-print-color-adjust: exact;
        print-color-adjust: exact;
      }
      .toolbar-shell {
        display: none !important;
      }
      .sheet-scroll {
        overflow: visible;
      }
      .sheet {
        max-width: none;
        min-width: 0;
        width: 100%;
        height: 194mm;
        border: none;
        border-radius: 0;
        box-shadow: none;
        padding: 0;
        display: flex;
        flex-direction: column;
      }
      .page-header {
        padding-bottom: 6px;
        margin-bottom: 6px;
      }
      .weeks-grid {
        flex: 1;
        grid-template-rows: repeat(4, 1fr);
        gap: 3.5px;
      }
      .week-card {
        padding: 4.5px 4.5px 4px;
      }
      .week-card.month-start {
        padding-top: 3.5px;
      }
      .week-card.is-current {
        border-color: var(--border);
        box-shadow: none;
        background: var(--paper);
      }
      .week-card.is-current.is-empty {
        background: var(--empty-bg);
      }
      .week-card.is-current.month-start {
        border-top-color: var(--month-border);
      }
      .current-week-label {
        display: none;
      }
      .week-events {
        gap: 2.5px;
      }
      .event {
        padding: 2px 3px 2px 4px;
      }
      .ev-date {
        font-size: 7.5px;
      }
      .ev-title {
        font-size: 8px;
        line-height: 1.2;
      }
    }
  </style>
</head>
<body>
  <div class="toolbar-shell">
    <div class="toolbar">
      <div class="toolbar-group">
        <div class="discipline-checks" role="group" aria-label="Disciplines">
          <label class="check-label" style="--chk-color:#15803d;">
            <input type="checkbox" id="chk-jodo" value="jodo" checked>
            <span class="check-dot" style="background:#15803d;"></span>
            <span>Jodo</span>
          </label>
          <label class="check-label" style="--chk-color:#2563eb;">
            <input type="checkbox" id="chk-iaido" value="iaido" checked>
            <span class="check-dot" style="background:#2563eb;"></span>
            <span>Iaido</span>
          </label>
          <label class="check-label" style="--chk-color:#b91c1c;">
            <input type="checkbox" id="chk-kendo" value="kendo" checked>
            <span class="check-dot" style="background:#b91c1c;"></span>
            <span>Kendo</span>
          </label>
        </div>
        <select id="sel-year" class="year-select" aria-label="Year"></select>
        <div class="lang-toggle" role="group" aria-label="Language">
          <button type="button" class="lang-btn is-active" data-lang="en">EN</button>
          <button type="button" class="lang-btn" data-lang="nl">NL</button>
        </div>
      </div>
      <div class="toolbar-group">
        <span id="sync-status" class="sync-status" aria-live="polite"></span>
      </div>
    </div>
  </div>

  <div class="sheet-scroll">
    <main class="sheet">
      <header class="page-header">
        <div class="title-group">
          <h1 id="cal-year" class="title-year"></h1>
          <h1 id="cal-feed-years" class="feed-years"></h1>
          <span id="cal-subtitle" class="title-sub"></span>
        </div>
        <div id="cal-legend" class="legend" aria-label="Category legend"></div>
      </header>
      <section id="weeks-grid" class="weeks-grid" aria-label="52 weeks calendar"></section>
      <section id="weeks-feed" class="weeks-feed" aria-label="Calendar weeks"></section>
    </main>
  </div>

  <script>
    (() => {
      "use strict";

      const PREFS_KEY = "nkr_calendar_prefs_v1";
      const EMBEDDED_CATEGORIES = __EMBEDDED_CATEGORIES_JSON__;
      const EMBEDDED_EVENTS = __EMBEDDED_EVENTS_JSON__;
      const EMBEDDED_YEARS = __EMBEDDED_YEARS_JSON__;
      const LAST_SYNCED_AT = __LAST_SYNCED_AT_JSON__;
      const mobileView = window.matchMedia("screen and (max-width: 768px)");

      const LOCALES = {
        en: {
          weekdays: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
          months: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
          calendarWord: "Calendar",
          otherLabel: "Other",
          currentWeek: "This week",
          syncText: (daysAgo, formattedDt) => {
            const unit = daysAgo === 1 ? "day" : "days";
            return `Last synced: ${daysAgo} ${unit} ago (${formattedDt})`;
          }
        },
        nl: {
          weekdays: ["Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo"],
          months: ["Jan", "Feb", "Mrt", "Apr", "Mei", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"],
          calendarWord: "Kalender",
          otherLabel: "Overig",
          currentWeek: "Deze week",
          syncText: (daysAgo, formattedDt) => {
            const unit = daysAgo === 1 ? "dag" : "dagen";
            return `Laatst gesynchroniseerd: ${daysAgo} ${unit} geleden (${formattedDt})`;
          }
        }
      };

      const nowYear = new Date().getFullYear();
      const defaultYear = EMBEDDED_YEARS.includes(nowYear)
        ? nowYear
        : EMBEDDED_YEARS[EMBEDDED_YEARS.length - 1];

      const state = {
        lang: "en",
        year: defaultYear,
        disciplines: { jodo: true, iaido: true, kendo: true }
      };

      const dom = {
        toolbarShell: document.querySelector(".toolbar-shell"),
        chkJodo: document.getElementById("chk-jodo"),
        chkIaido: document.getElementById("chk-iaido"),
        chkKendo: document.getElementById("chk-kendo"),
        selYear: document.getElementById("sel-year"),
        langBtns: Array.from(document.querySelectorAll(".lang-btn")),
        syncStatus: document.getElementById("sync-status"),
        calYear: document.getElementById("cal-year"),
        calFeedYears: document.getElementById("cal-feed-years"),
        calSubtitle: document.getElementById("cal-subtitle"),
        calLegend: document.getElementById("cal-legend"),
        weeksGrid: document.getElementById("weeks-grid"),
        weeksFeed: document.getElementById("weeks-feed")
      };

      function hexToRgb(hex) {
        let cleaned = String(hex || "").trim().replace(/^#/, "");
        if (cleaned.length === 3) {
          cleaned = cleaned.split("").map((c) => c + c).join("");
        }
        if (cleaned.length !== 6) return [100, 116, 139];
        const r = parseInt(cleaned.slice(0, 2), 16);
        const g = parseInt(cleaned.slice(2, 4), 16);
        const b = parseInt(cleaned.slice(4, 6), 16);
        return Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)
          ? [100, 116, 139]
          : [r, g, b];
      }

      function mixWithWhiteHex(hex, strength) {
        const rgb = hexToRgb(hex).map((c) =>
          Math.max(0, Math.min(255, Math.round(255 - strength * (255 - c))))
        );
        return "#" + rgb.map((v) => v.toString(16).padStart(2, "0")).join("");
      }

      function parseIsoDate(iso) {
        const [y, m, d] = iso.split("-").map(Number);
        return new Date(Date.UTC(y, m - 1, d));
      }

      function toIsoDate(utcDate) {
        const y = utcDate.getUTCFullYear();
        const m = String(utcDate.getUTCMonth() + 1).padStart(2, "0");
        const d = String(utcDate.getUTCDate()).padStart(2, "0");
        return `${y}-${m}-${d}`;
      }

      function localTodayIso() {
        const now = new Date();
        return toIsoDate(new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())));
      }

      function addDaysUtc(utcDate, days) {
        const copy = new Date(utcDate.getTime());
        copy.setUTCDate(copy.getUTCDate() + days);
        return copy;
      }

      function isoWeekMonday(year, weekNum) {
        const jan4 = new Date(Date.UTC(year, 0, 4));
        const isoDow = jan4.getUTCDay() || 7;
        const w1Monday = addDaysUtc(jan4, -(isoDow - 1));
        return addDaysUtc(w1Monday, (weekNum - 1) * 7);
      }

      function isoWeekdayIndex(utcDate) {
        const d = utcDate.getUTCDay();
        return d === 0 ? 6 : d - 1;
      }

      function formatWeekRange(startUtc, endUtc, lang) {
        const loc = LOCALES[lang];
        const sMon = loc.months[startUtc.getUTCMonth()];
        const eMon = loc.months[endUtc.getUTCMonth()];
        const sDay = startUtc.getUTCDate();
        const eDay = endUtc.getUTCDate();
        const sYear = startUtc.getUTCFullYear();
        const eYear = endUtc.getUTCFullYear();
        if (sYear === eYear && startUtc.getUTCMonth() === endUtc.getUTCMonth()) {
          return `${sDay}\u2013${eDay} ${sMon}`;
        }
        if (sYear === eYear) {
          return `${sDay} ${sMon}\u2013${eDay} ${eMon}`;
        }
        return `${sDay} ${sMon} ${String(sYear).slice(-2)}\u2013${eDay} ${eMon} ${String(eYear).slice(-2)}`;
      }

      function formatEventDateRange(startIso, endIso, lang) {
        const loc = LOCALES[lang];
        const s = parseIsoDate(startIso);
        const e = parseIsoDate(endIso || startIso);
        const sWd = loc.weekdays[isoWeekdayIndex(s)];
        const eWd = loc.weekdays[isoWeekdayIndex(e)];
        const sMon = loc.months[s.getUTCMonth()];
        const eMon = loc.months[e.getUTCMonth()];
        const sDay = s.getUTCDate();
        const eDay = e.getUTCDate();
        const sYear = s.getUTCFullYear();
        const eYear = e.getUTCFullYear();

        if (startIso === endIso) {
          return `${sWd} ${sDay} ${sMon}`;
        }
        if (sYear === eYear && s.getUTCMonth() === e.getUTCMonth()) {
          return `${sWd} ${sDay}\u2013${eWd} ${eDay} ${sMon}`;
        }
        if (sYear === eYear) {
          return `${sWd} ${sDay} ${sMon}\u2013${eWd} ${eDay} ${eMon}`;
        }
        return `${sWd} ${sDay} ${sMon} ${String(sYear).slice(-2)}\u2013${eWd} ${eDay} ${eMon} ${String(eYear).slice(-2)}`;
      }

      function formatSyncTimestamp(isoTs, lang) {
        const syncedDate = new Date(isoTs);
        if (Number.isNaN(syncedDate.getTime())) {
          return { daysAgo: 0, formatted: String(isoTs) };
        }
        const diffMs = Math.max(0, Date.now() - syncedDate.getTime());
        const daysAgo = Math.floor(diffMs / 86400000);
        const day = syncedDate.getDate();
        const monthRaw = LOCALES[lang].months[syncedDate.getMonth()];
        const monthLabel = lang === "nl" ? monthRaw.toLowerCase() : monthRaw;
        const year = syncedDate.getFullYear();
        const hh = String(syncedDate.getHours()).padStart(2, "0");
        const mm = String(syncedDate.getMinutes()).padStart(2, "0");
        return { daysAgo, formatted: `${day} ${monthLabel} ${year}, ${hh}:${mm}` };
      }

      function savePrefs() {
        try {
          localStorage.setItem(
            PREFS_KEY,
            JSON.stringify({
              lang: state.lang,
              year: state.year,
              disciplines: state.disciplines
            })
          );
        } catch (_) {
          // Ignore storage errors in restricted browsing modes
        }
      }

      function loadPrefs() {
        try {
          const raw = localStorage.getItem(PREFS_KEY);
          if (!raw) return;
          const p = JSON.parse(raw);
          if (p.lang === "en" || p.lang === "nl") state.lang = p.lang;
          if (EMBEDDED_YEARS.includes(Number(p.year))) state.year = Number(p.year);
          if (p.disciplines && typeof p.disciplines === "object") {
            state.disciplines = {
              jodo: Boolean(p.disciplines.jodo),
              iaido: Boolean(p.disciplines.iaido),
              kendo: Boolean(p.disciplines.kendo)
            };
          }
        } catch (_) {
          // Ignore malformed stored preferences
        }
      }

      function activeDisciplinesList() {
        return ["jodo", "iaido", "kendo"].filter((k) => state.disciplines[k]);
      }

      function getFilteredEvents() {
        const activeSet = new Set(activeDisciplinesList());
        if (activeSet.size === 0) return [];
        return EMBEDDED_EVENTS.filter((ev) => {
          const discs = Array.isArray(ev.disciplines) && ev.disciplines.length > 0
            ? ev.disciplines
            : [ev.category || "other"];
          return discs.some((d) => activeSet.has(d));
        });
      }

      function computeSubtitle(lang, activeList) {
        const calWord = LOCALES[lang].calendarWord;
        const names = activeList.map((k) => (EMBEDDED_CATEGORIES[k] || { label: k }).label);
        if (names.length === 0) return `NKR ${calWord}`;
        if (names.length === 1) return `${names[0]} ${calWord}`;
        if (names.length === 2) return `${names[0]} & ${names[1]} ${calWord}`;
        return `${names.slice(0, -1).join(", ")} & ${names[names.length - 1]} ${calWord}`;
      }

      function buildYearWeeks(year, events, lang, todayIso) {
        const yearStartIso = `${year}-01-01`;
        const yearEndIso = `${year}-12-31`;
        const locMonths = LOCALES[lang].months;

        const yearEvents = events.filter(
          (ev) => (ev.end_date || ev.start_date) >= yearStartIso && ev.start_date <= yearEndIso
        );

        const weeks = [];
        for (let w = 1; w <= 52; w += 1) {
          const monday = isoWeekMonday(year, w);
          const sunday = addDaysUtc(monday, 6);
          const mondayIso = toIsoDate(monday);
          const sundayIso = toIsoDate(sunday);

          let monthBadge = w === 1 ? locMonths[0].toUpperCase() : null;
          if (!monthBadge) {
            for (let offset = 0; offset < 7; offset += 1) {
              const d = addDaysUtc(monday, offset);
              if (d.getUTCFullYear() === year && d.getUTCDate() === 1) {
                monthBadge = locMonths[d.getUTCMonth()].toUpperCase();
                break;
              }
            }
          }

          const matchStart = w === 1 && yearStartIso < mondayIso ? yearStartIso : mondayIso;
          const matchEnd = w === 52 && yearEndIso > sundayIso ? yearEndIso : sundayIso;

          const weekEvents = yearEvents.filter((ev) => {
            const evEnd = ev.end_date || ev.start_date;
            return ev.start_date <= matchEnd && evEnd >= matchStart;
          });

          weeks.push({
            weekNum: w,
            code: `W${String(w).padStart(2, "0")}`,
            rangeLabel: formatWeekRange(parseIsoDate(matchStart), parseIsoDate(matchEnd), lang),
            monthBadge,
            isCurrent: todayIso >= yearStartIso && todayIso <= yearEndIso
              && todayIso >= matchStart && todayIso <= matchEnd,
            events: weekEvents
          });
        }
        return weeks;
      }

      function buildFeedWeeks(years, events, lang, todayIso) {
        const first = parseIsoDate(`${years[0]}-01-01`);
        const last = parseIsoDate(`${years[years.length - 1]}-12-31`);
        const firstMonday = addDaysUtc(first, -isoWeekdayIndex(first));
        const weeks = [];
        for (let monday = firstMonday; monday <= last; monday = addDaysUtc(monday, 7)) {
          const sunday = addDaysUtc(monday, 6);
          const start = toIsoDate(monday);
          const end = toIsoDate(sunday);
          const weekYear = addDaysUtc(monday, 3).getUTCFullYear();
          const weekNum = Math.round((monday - isoWeekMonday(weekYear, 1)) / 604800000) + 1;
          const monthStart = Array.from({ length: 7 }, (_, offset) => addDaysUtc(monday, offset))
            .find((day) => day.getUTCDate() === 1);
          weeks.push({
            start,
            code: `${weekYear} · W${String(weekNum).padStart(2, "0")}`,
            rangeLabel: formatWeekRange(monday, sunday, lang),
            monthBadge: monthStart ? LOCALES[lang].months[monthStart.getUTCMonth()].toUpperCase() : null,
            isCurrent: todayIso >= start && todayIso <= end,
            events: events.filter((ev) => ev.start_date <= end && (ev.end_date || ev.start_date) >= start)
          });
        }
        return weeks;
      }

      function renderToolbarText() {
        document.documentElement.lang = state.lang;
        dom.langBtns.forEach((btn) => {
          btn.classList.toggle("is-active", btn.dataset.lang === state.lang);
        });
        const { daysAgo, formatted } = formatSyncTimestamp(LAST_SYNCED_AT, state.lang);
        dom.syncStatus.textContent = LOCALES[state.lang].syncText(daysAgo, formatted);
        dom.syncStatus.title = `${LAST_SYNCED_AT} · ${EMBEDDED_EVENTS.length} events`;
      }

      function render() {
        lastRenderedDate = localTodayIso();
        const activeList = activeDisciplinesList();
        const filteredEvents = getFilteredEvents();
        const weeks = buildYearWeeks(state.year, filteredEvents, state.lang, lastRenderedDate);
        const feedWeeks = buildFeedWeeks(EMBEDDED_YEARS, filteredEvents, state.lang, lastRenderedDate);
        const onlyKendo = activeList.length === 1 && activeList[0] === "kendo";

        const subtitle = computeSubtitle(state.lang, activeList);
        document.title = `${state.year} — ${subtitle}`;
        dom.calYear.textContent = String(state.year);
        dom.calFeedYears.textContent = EMBEDDED_YEARS.length === 1
          ? String(EMBEDDED_YEARS[0])
          : `${EMBEDDED_YEARS[0]}–${EMBEDDED_YEARS[EMBEDDED_YEARS.length - 1]}`;
        dom.calSubtitle.textContent = subtitle;

        const usedCats = new Set();
        (mobileView.matches ? feedWeeks : weeks)
          .forEach((w) => w.events.forEach((e) => usedCats.add(e.category)));
        const legendKeys = [];
        for (const key of ["iaido", "jodo", "joint", "kendo", "other"]) {
          const isBase = activeList.includes(key);
          const isJointUsed = key === "joint" && usedCats.has("joint");
          const isOtherUsed = key === "other" && usedCats.has("other");
          if (isBase || isJointUsed || isOtherUsed) {
            legendKeys.push(key);
          }
        }
        dom.calLegend.replaceChildren();
        for (const key of legendKeys) {
          const info = EMBEDDED_CATEGORIES[key] || { label: key, color: "#64748b" };
          const item = document.createElement("span");
          item.className = "legend-item";
          const dot = document.createElement("span");
          dot.className = "legend-dot";
          dot.style.background = info.color;
          const lbl = document.createElement("span");
          if (key === "other") {
            lbl.textContent = LOCALES[state.lang].otherLabel;
          } else if (key === "joint" && onlyKendo) {
            lbl.textContent = "Joint";
          } else {
            lbl.textContent = info.label;
          }
          item.append(dot, lbl);
          dom.calLegend.appendChild(item);
        }

        const feedAnchor = mobileView.matches
          ? Array.from(dom.weeksFeed.children).find((card) =>
              card.getBoundingClientRect().bottom > dom.toolbarShell.getBoundingClientRect().bottom)
          : null;
        const anchorStart = feedAnchor && feedAnchor.dataset.weekStart;
        const anchorTop = feedAnchor && feedAnchor.getBoundingClientRect().top;
        renderWeeks(weeks, dom.weeksGrid);
        renderWeeks(feedWeeks, dom.weeksFeed);
        if (anchorStart) {
          const replacement = dom.weeksFeed.querySelector(`[data-week-start="${anchorStart}"]`);
          if (replacement) window.scrollBy(0, replacement.getBoundingClientRect().top - anchorTop);
        }

        renderToolbarText();
      }

      function renderWeeks(weeks, container) {
        container.replaceChildren();
        for (const week of weeks) {
          const card = document.createElement("article");
          card.className = "week-card";
          if (week.start) card.dataset.weekStart = week.start;
          if (week.monthBadge) card.classList.add("month-start");
          if (week.events.length === 0) card.classList.add("is-empty");
          if (week.isCurrent) card.classList.add("is-current");

          const header = document.createElement("header");
          header.className = "week-header";

          const top = document.createElement("div");
          top.className = "week-top";
          const num = document.createElement("span");
          num.className = "week-num";
          num.textContent = week.code;
          top.appendChild(num);

          if (week.monthBadge) {
            const badge = document.createElement("span");
            badge.className = "month-badge";
            badge.textContent = week.monthBadge;
            top.appendChild(badge);
          }

          const range = document.createElement("div");
          range.className = "week-range";
          range.textContent = week.rangeLabel;
          header.append(top, range);
          if (week.isCurrent) {
            const label = document.createElement("div");
            label.className = "current-week-label";
            label.textContent = LOCALES[state.lang].currentWeek;
            header.appendChild(label);
          }

          const eventsContainer = document.createElement("div");
          eventsContainer.className = "week-events";

          for (const ev of week.events) {
            const catColor = (EMBEDDED_CATEGORIES[ev.category] || EMBEDDED_CATEGORIES.other || { color: "#64748b" }).color;
            const tint = mixWithWhiteHex(catColor, 0.085);
            const hover = mixWithWhiteHex(catColor, 0.15);

            const el = ev.url ? document.createElement("a") : document.createElement("div");
            el.className = ev.url ? "event is-link" : "event";
            if (ev.url) {
              el.href = ev.url;
              el.target = "_blank";
              el.rel = "noopener noreferrer";
            }
            el.title = ev.location ? `${ev.summary} — ${ev.location}` : ev.summary;
            el.style.setProperty("--ev-color", catColor);
            el.style.setProperty("--ev-tint", tint);
            el.style.setProperty("--ev-hover", hover);

            const dateSpan = document.createElement("span");
            dateSpan.className = "ev-date";
            dateSpan.textContent = formatEventDateRange(ev.start_date, ev.end_date || ev.start_date, state.lang);

            const titleSpan = document.createElement("span");
            titleSpan.className = "ev-title";
            titleSpan.textContent = ev.summary;

            el.append(dateSpan, titleSpan);
            eventsContainer.appendChild(el);
          }

          card.append(header, eventsContainer);
          container.appendChild(card);
        }
      }

      function scrollToFeedStart() {
        if (!mobileView.matches) return;
        const cards = dom.weeksFeed.querySelectorAll(".week-card");
        const current = dom.weeksFeed.querySelector(".is-current");
        const target = current || (lastRenderedDate < cards[0].dataset.weekStart
          ? cards[0] : cards[cards.length - 1]);
        const top = target.getBoundingClientRect().top + window.scrollY
          - dom.toolbarShell.getBoundingClientRect().height - 10;
        window.scrollTo(0, top);
      }

      function initYearSelect() {
        dom.selYear.replaceChildren();
        for (const yr of EMBEDDED_YEARS) {
          const opt = document.createElement("option");
          opt.value = String(yr);
          opt.textContent = String(yr);
          dom.selYear.appendChild(opt);
        }
        dom.selYear.value = String(state.year);
      }

      function bindEvents() {
        for (const [el, key] of [
          [dom.chkJodo, "jodo"],
          [dom.chkIaido, "iaido"],
          [dom.chkKendo, "kendo"]
        ]) {
          el.checked = state.disciplines[key];
          el.addEventListener("change", () => {
            state.disciplines[key] = el.checked;
            savePrefs();
            render();
          });
        }

        dom.selYear.addEventListener("change", () => {
          state.year = Number(dom.selYear.value);
          savePrefs();
          render();
        });

        dom.langBtns.forEach((btn) => {
          btn.addEventListener("click", () => {
            state.lang = btn.dataset.lang === "nl" ? "nl" : "en";
            savePrefs();
            render();
          });
        });
      }

      let lastRenderedDate;
      loadPrefs();
      initYearSelect();
      bindEvents();
      render();
      requestAnimationFrame(scrollToFeedStart);
      mobileView.addEventListener("change", () => {
        render();
        requestAnimationFrame(scrollToFeedStart);
      });
      setInterval(() => {
        if (localTodayIso() !== lastRenderedDate) render();
        else renderToolbarText();
      }, 60000);
    })();
  </script>
</body>
</html>
"""


def _safe_script_json(payload: Any) -> str:
    """Serialize JSON for inline `<script>` embedding without premature tag close."""
    return json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")


def render_combined_web_html(
    categories: dict[str, dict[str, str]],
    events: list[WebCalendarEvent],
    synced_at: datetime.datetime,
) -> str:
    """Render a self-contained static combined web calendar with embedded event data."""
    years = collect_event_years(events) or [synced_at.year]
    serialized_events = [
        {
            "summary": ev.summary,
            "start_date": ev.start_date.isoformat(),
            "end_date": ev.end_date.isoformat(),
            "category": ev.category,
            "disciplines": list(ev.disciplines),
            "url": ev.url,
            "location": ev.location,
        }
        for ev in events
    ]
    return (
        _COMBINED_WEB_HTML_TEMPLATE
        .replace("__EMBEDDED_CATEGORIES_JSON__", _safe_script_json(categories))
        .replace("__EMBEDDED_EVENTS_JSON__", _safe_script_json(serialized_events))
        .replace("__EMBEDDED_YEARS_JSON__", _safe_script_json(years))
        .replace(
            "__LAST_SYNCED_AT_JSON__",
            _safe_script_json(synced_at.isoformat(timespec="seconds")),
        )
    )


def resolve_input_path(raw_path: str) -> Path:
    """Resolve `raw_path` relative to CWD first, falling back to `SCRIPT_DIR`."""
    candidate = Path(raw_path)
    if candidate.exists():
        return candidate
    script_relative = SCRIPT_DIR / raw_path
    if script_relative.exists():
        return script_relative
    return candidate


def load_last_synced_at(cache_path: Path) -> datetime.datetime:
    """Return the persisted sync time, falling back to the cache file time."""
    data = load_toml_text(cache_path.read_text(encoding="utf-8"))
    raw_timestamp = data.get("last_synced_at")
    if isinstance(raw_timestamp, str):
        try:
            return datetime.datetime.fromisoformat(raw_timestamp)
        except ValueError:
            print(
                f"Warning: Invalid last_synced_at in {cache_path}; "
                "using cache file timestamp.",
                file=sys.stderr,
            )
    return datetime.datetime.fromtimestamp(cache_path.stat().st_mtime).astimezone()


def sync_webcal_cache(
    cache_path: Path, feeds: list[tuple[str, str]], require_all: bool = False
) -> tuple[bool, int, int, dict[str, int]]:
    """Fetch live webcal feeds and merge non-destructively into `cache_path`."""
    existing_categories: dict[str, dict[str, Any]] = {}
    existing_events: list[dict[str, Any]] = []
    existing_last_synced_at: str | None = None
    if cache_path.exists():
        existing_data = load_toml_text(cache_path.read_text(encoding="utf-8"))
        raw_last_synced_at = existing_data.get("last_synced_at")
        if isinstance(raw_last_synced_at, str):
            existing_last_synced_at = raw_last_synced_at
        raw_cats = existing_data.get("categories", {})
        if isinstance(raw_cats, dict):
            existing_categories = raw_cats
        raw_events = existing_data.get("events", [])
        if isinstance(raw_events, list):
            existing_events = [ev for ev in raw_events if isinstance(ev, dict)]

    raw_incoming: list[dict[str, Any]] = []
    feeds_ok = 0
    for source_name, raw_url in feeds:
        try:
            ics_text = fetch_feed_text(raw_url)
            feed_lines = {line.strip().upper() for line in ics_text.splitlines()}
            if "BEGIN:VCALENDAR" not in feed_lines or "END:VCALENDAR" not in feed_lines:
                raise ValueError("Response is not a complete iCalendar feed")
            parsed = parse_ics_text(ics_text, source_name)
            raw_incoming.extend(parsed)
            feeds_ok += 1
            print(
                f"Synced {source_name}: {len(parsed)} event(s) from "
                f"{unwrap_ical_url(raw_url)}"
            )
        except (OSError, ValueError) as exc:
            print(
                f"Warning: Failed to sync {source_name} ({raw_url}): {exc}",
                file=sys.stderr,
            )

    if feeds_ok == 0 or (require_all and feeds_ok != len(feeds)):
        return (
            False,
            feeds_ok,
            len(feeds),
            {"preserved": len(existing_events), "added": 0, "updated": 0, "samples": 0},
        )

    incoming = deduplicate_ics_events(raw_incoming)
    categories, merged_events, stats = merge_with_existing(
        existing_categories=existing_categories,
        existing_events=existing_events,
        incoming_events=incoming,
        include_samples=False,
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    last_synced_at = existing_last_synced_at
    if feeds_ok == len(feeds):
        last_synced_at = datetime.datetime.now().astimezone().isoformat(
            timespec="seconds"
        )
    cache_path.write_text(
        dump_events_toml(categories, merged_events, last_synced_at), encoding="utf-8"
    )
    return True, feeds_ok, len(feeds), stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Sync live NKR webcal:// feeds into a dedicated cache "
            "(default: web_events.toml) and generate the standalone static web "
            "calendar HTML (default: nkr_cal.html)."
        )
    )
    parser.add_argument(
        "--cache",
        default="web_events.toml",
        help="Dedicated webcal cache TOML path (default: web_events.toml)",
    )
    parser.add_argument(
        "--feeds",
        nargs="+",
        default=None,
        help="Optional override iCal / webcal:// URLs (defaults to Jodo, Iaido, Kendo).",
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip live webcal sync and generate nkr_cal.html directly from --cache.",
    )
    parser.add_argument(
        "--require-all-feeds",
        action="store_true",
        help="Fail without updating the cache or HTML if any feed fails.",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="nkr_cal.html",
        help="Output HTML file path (default: nkr_cal.html)",
    )
    args = parser.parse_args(argv)

    cache_path = resolve_input_path(args.cache)
    feeds: list[tuple[str, str]] = (
        [(unwrap_ical_url(url), url) for url in args.feeds]
        if args.feeds
        else list(DEFAULT_FEED_URLS.items())
    )

    if args.no_sync:
        if not cache_path.exists():
            print(
                f"Error: Cache file not found for --no-sync: {cache_path}",
                file=sys.stderr,
            )
            return 1
        synced_at = load_last_synced_at(cache_path)
    else:
        sync_ok, feeds_ok, total_feeds, stats = sync_webcal_cache(
            cache_path, feeds, require_all=args.require_all_feeds
        )
        if not sync_ok:
            if args.require_all_feeds:
                print(
                    f"Error: Synced only {feeds_ok}/{total_feeds} feeds; "
                    "cache and HTML were not updated.",
                    file=sys.stderr,
                )
                return 1
            if not cache_path.exists():
                print(
                    f"Error: Live webcal sync failed for all {total_feeds} feed(s) "
                    f"and no local cache exists at {cache_path}.",
                    file=sys.stderr,
                )
                return 1
            print(
                f"Warning: Live webcal sync failed for all {total_feeds} feed(s); "
                f"falling back to cached events in {cache_path}.",
                file=sys.stderr,
            )
            synced_at = load_last_synced_at(cache_path)
        else:
            synced_at = load_last_synced_at(cache_path)
            print(
                f"Updated cache {cache_path} ({feeds_ok}/{total_feeds} feeds, "
                f"preserved={stats['preserved']}, added={stats['added']}, "
                f"updated={stats['updated']})"
            )

    categories, events = load_web_calendar_data(cache_path)
    web_html = render_combined_web_html(categories, events, synced_at)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(web_html, encoding="utf-8")
    print(
        f"Generated {out_path} ({len(events)} events, years={collect_event_years(events)}, "
        f"synced {synced_at.isoformat(timespec='seconds')})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
