#!/usr/bin/env python3
"""Import NKR .ics calendar files into events.toml without deleting past events.

Reads one or more RFC 5545 .ics feeds, deduplicates events across feeds, infers
discipline categories (`iaido`, `jodo`, `kendo`, `other`), and merges them into
`events.toml` while preserving all previously stored and manual events.
"""

from __future__ import annotations

import argparse
import datetime
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from toml_utils import dump_events_toml, load_toml_text

DEFAULT_FEED_URLS: dict[str, str] = {
    "nkr_iaido.ics": (
        "https://nkr.nl/nkr350/wsp/"
        "?post_type=tribe_events&tribe_events_cat=iaido&ical=1&eventDisplay=list"
    ),
    "nkr_jodo.ics": (
        "https://nkr.nl/nkr350/wsp/"
        "?post_type=tribe_events&tribe_events_cat=jodo&ical=1&eventDisplay=list"
    ),
    "nkr_kendo.ics": (
        "https://nkr.nl/nkr350/wsp/"
        "?post_type=tribe_events&tribe_events_cat=kendo&ical=1&eventDisplay=list"
    ),
}

DEFAULT_CATEGORIES: dict[str, dict[str, str]] = {
    "iaido": {"label": "Iaido", "color": "#2563eb"},  # Indigo Blue
    "jodo": {"label": "Jodo", "color": "#15803d"},  # Forest Green
    "joint": {"label": "Iaido & Jodo", "color": "#7c3aed"},  # Royal Purple
    "kendo": {"label": "Kendo", "color": "#b91c1c"},  # Crimson Red
    "other": {"label": "Other", "color": "#64748b"},  # Slate Gray
}

SAMPLE_2027_EVENTS: list[dict[str, Any]] = [
    {
        "uid": "sample-2027-iaido-winter",
        "summary": "NKR Iaido Winter Seminar",
        "start_date": "2027-01-23",
        "end_date": "2027-01-24",
        "category": "iaido",
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
    {
        "uid": "sample-2027-jodo-central-feb",
        "summary": "Central Jodo Keiko",
        "start_date": "2027-02-14",
        "end_date": "2027-02-14",
        "category": "jodo",
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
    {
        "uid": "sample-2027-nk-iaido",
        "summary": "NK Iaido 2027",
        "start_date": "2027-03-20",
        "end_date": "2027-03-21",
        "category": "iaido",
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
    {
        "uid": "sample-2027-jodo-spring",
        "summary": "NKR Jodo Spring Seminar",
        "start_date": "2027-05-15",
        "end_date": "2027-05-16",
        "category": "jodo",
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
    {
        "uid": "sample-2027-dan-grading-jun",
        "summary": "Iaido & Jodo Dan Grading",
        "start_date": "2027-06-27",
        "end_date": "2027-06-27",
        "category": "iaido",
        "disciplines": ["iaido", "jodo"],
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
    {
        "uid": "sample-2027-nk-jodo",
        "summary": "NK Jodo 2027",
        "start_date": "2027-09-18",
        "end_date": "2027-09-19",
        "category": "jodo",
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
    {
        "uid": "sample-2027-iaido-autumn",
        "summary": "Autumn Iaido Gasshuku",
        "start_date": "2027-10-16",
        "end_date": "2027-10-17",
        "category": "iaido",
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
    {
        "uid": "sample-2027-nk-kendo",
        "summary": "NK Kendo 2027",
        "start_date": "2027-11-28",
        "end_date": "2027-11-28",
        "category": "kendo",
        "url": "https://nkr.nl/nkr350/wsp/",
        "sample": True,
    },
]


def unfold_ics_lines(raw_text: str) -> list[str]:
    """Unfold RFC 5545 folded lines (CRLF/LF followed by space or tab)."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    unfolded: list[str] = []
    for line in normalized.split("\n"):
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    return unfolded


def unescape_ics_text(value: str) -> str:
    """Decode standard RFC 5545 backslash text escapes."""
    out: list[str] = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt in (",", ";", "\\"):
                out.append(nxt)
            else:
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def split_ics_property(line: str) -> tuple[str, dict[str, str], str] | None:
    """Parse an ICS property line into `(name, params, value)`."""
    in_quotes = False
    colon_idx = -1
    for idx, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            colon_idx = idx
            break
    if colon_idx == -1:
        return None

    head = line[:colon_idx]
    value = line[colon_idx + 1 :]

    # Split head on semicolons outside quotes.
    segments: list[str] = []
    buf: list[str] = []
    in_quotes = False
    for ch in head:
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
        elif ch == ";" and not in_quotes:
            segments.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    segments.append("".join(buf))

    name = segments[0].strip().upper()
    params: dict[str, str] = {}
    for seg in segments[1:]:
        if "=" in seg:
            p_key, p_val = seg.split("=", 1)
            params[p_key.strip().upper()] = p_val.strip().strip('"')
    return name, params, value


def parse_ics_date(params: dict[str, str], value: str) -> tuple[datetime.date, bool] | None:
    """Extract `(date, is_pure_date)` from an ICS DTSTART/DTEND property."""
    cleaned = value.strip()
    match = re.match(r"^(\d{4})(\d{2})(\d{2})", cleaned)
    if not match:
        return None
    year, month, day = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    parsed = datetime.date(year, month, day)
    is_pure_date = params.get("VALUE", "").upper() == "DATE" or "T" not in cleaned
    return parsed, is_pure_date


def unwrap_ical_url(url: str) -> str:
    """Unwrap Google Calendar `cid=` wrappers and convert `webcal://` to `https://`."""
    cleaned = url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.netloc.lower().endswith("google.com") and parsed.path.startswith(
        "/calendar/render"
    ):
        cid_values = urllib.parse.parse_qs(parsed.query).get("cid", [])
        if cid_values and cid_values[0].strip():
            cleaned = cid_values[0].strip()
    if cleaned.lower().startswith("webcal://"):
        cleaned = "https://" + cleaned[len("webcal://") :]
    return cleaned


def fetch_feed_bytes(url: str, timeout: int = 30) -> bytes:
    """Fetch raw bytes from an iCalendar URL (`webcal://`, `https://`, or `cid=`)."""
    resolved_url = unwrap_ical_url(url)
    req = urllib.request.Request(
        resolved_url,
        headers={"User-Agent": "NKR-Calendar-Sync/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_feed_text(url: str, timeout: int = 30) -> str:
    """Fetch and UTF-8 decode an iCalendar feed without writing to disk."""
    return fetch_feed_bytes(url, timeout=timeout).decode("utf-8-sig", errors="replace")


def fetch_feed(url: str, dest_path: Path) -> None:
    """Download an iCalendar feed to `dest_path`."""
    data = fetch_feed_bytes(url)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(data)


def infer_category_and_disciplines(
    categories_raw: str,
    summary: str,
    filename: str,
) -> tuple[str, list[str] | None]:
    """Infer category & disciplines, checking SUMMARY before CATEGORIES and filename."""
    summary_lower = summary.lower()
    cats_lower = categories_raw.lower()

    disciplines = [kw for kw in ("iaido", "jodo", "kendo") if kw in summary_lower]
    if not disciplines:
        disciplines = [kw for kw in ("iaido", "jodo", "kendo") if kw in cats_lower]
    if not disciplines:
        fname_lower = filename.lower()
        disciplines = [kw for kw in ("iaido", "jodo", "kendo") if kw in fname_lower]

    if "iaido" in disciplines and "jodo" in disciplines:
        return "joint", disciplines
    if len(disciplines) == 1:
        return disciplines[0], None
    if disciplines:
        return disciplines[0], disciplines
    return "other", None


def parse_ics_text(text: str, source_name: str) -> list[dict[str, Any]]:
    """Parse VEVENT entries from raw iCalendar text."""
    lines = unfold_ics_lines(text)

    events: list[dict[str, Any]] = []
    in_vevent = False
    nested_depth = 0
    props: dict[str, tuple[dict[str, str], str]] = {}

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        upper = stripped.upper()
        if upper == "BEGIN:VEVENT":
            in_vevent = True
            nested_depth = 0
            props = {}
            continue
        if upper == "END:VEVENT":
            if in_vevent:
                event = _build_event_from_props(props, source_name)
                if event is not None:
                    events.append(event)
            in_vevent = False
            props = {}
            continue
        if not in_vevent:
            continue
        if upper.startswith("BEGIN:"):
            nested_depth += 1
            continue
        if upper.startswith("END:"):
            nested_depth = max(0, nested_depth - 1)
            continue
        if nested_depth > 0:
            continue

        parsed = split_ics_property(line)
        if parsed is None:
            continue
        name, params, val = parsed
        props[name] = (params, val)

    return events


def parse_ics_file(ics_path: Path) -> list[dict[str, Any]]:
    """Parse VEVENT entries from an .ics file."""
    text = ics_path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_ics_text(text, ics_path.name)


def _build_event_from_props(
    props: dict[str, tuple[dict[str, str], str]],
    source_name: str,
) -> dict[str, Any] | None:
    if "DTSTART" not in props:
        return None
    start_parsed = parse_ics_date(*props["DTSTART"])
    if start_parsed is None:
        return None
    start_dt, start_is_pure = start_parsed

    end_dt = start_dt
    if "DTEND" in props:
        end_parsed = parse_ics_date(*props["DTEND"])
        if end_parsed is not None:
            raw_end_dt, end_is_pure = end_parsed
            if (start_is_pure or end_is_pure) and raw_end_dt > start_dt:
                end_dt = raw_end_dt - datetime.timedelta(days=1)
            elif raw_end_dt >= start_dt:
                end_dt = raw_end_dt

    summary = (
        unescape_ics_text(props["SUMMARY"][1]).strip()
        if "SUMMARY" in props
        else "Untitled Event"
    )
    uid = unescape_ics_text(props["UID"][1]).strip() if "UID" in props else ""
    url = unescape_ics_text(props["URL"][1]).strip() if "URL" in props else ""
    location = (
        unescape_ics_text(props["LOCATION"][1]).strip()
        if "LOCATION" in props
        else ""
    )
    categories_raw = (
        unescape_ics_text(props["CATEGORIES"][1]).strip()
        if "CATEGORIES" in props
        else ""
    )

    category, disciplines = infer_category_and_disciplines(
        categories_raw, summary, source_name
    )
    event: dict[str, Any] = {
        "uid": uid,
        "summary": summary,
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "category": category,
        "source": source_name,
    }
    if disciplines:
        event["disciplines"] = disciplines
    if url:
        event["url"] = url
    if location:
        event["location"] = location
    return event


def _merge_sources(existing_source: str, new_source: str) -> str:
    items: list[str] = []
    for raw in (existing_source, new_source):
        for part in str(raw or "").split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)
    return ", ".join(items)


def _fallback_key(event: dict[str, Any]) -> tuple[str, str]:
    return (
        str(event.get("start_date", "")).strip(),
        str(event.get("summary", "")).strip().lower(),
    )


def deduplicate_ics_events(raw_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate events imported across multiple .ics feeds."""
    deduped: list[dict[str, Any]] = []
    by_uid: dict[str, dict[str, Any]] = {}
    by_fallback: dict[tuple[str, str], dict[str, Any]] = {}

    for ev in raw_events:
        uid = str(ev.get("uid", "")).strip()
        fb_key = _fallback_key(ev)
        existing = by_uid.get(uid) if uid else None
        if existing is None:
            existing = by_fallback.get(fb_key)

        if existing is None:
            copy = dict(ev)
            deduped.append(copy)
            if uid:
                by_uid[uid] = copy
            by_fallback[fb_key] = copy
        else:
            existing["source"] = _merge_sources(
                existing.get("source", ""), ev.get("source", "")
            )
            if not existing.get("url") and ev.get("url"):
                existing["url"] = ev["url"]
            if not existing.get("location") and ev.get("location"):
                existing["location"] = ev["location"]
            if not existing.get("disciplines") and ev.get("disciplines"):
                existing["disciplines"] = list(ev["disciplines"])
            if existing.get("category") == "other" and ev.get("category") != "other":
                existing["category"] = ev["category"]

    return deduped


def merge_with_existing(
    existing_categories: dict[str, dict[str, Any]],
    existing_events: list[dict[str, Any]],
    incoming_events: list[dict[str, Any]],
    include_samples: bool,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Non-destructively merge incoming ICS events into existing TOML state.

    Existing events are NEVER removed even if they have dropped out of the
    upstream .ics feed.
    """
    categories: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in DEFAULT_CATEGORIES.items()
    }
    for cat_key, cat_val in existing_categories.items():
        if isinstance(cat_val, dict):
            merged_cat = dict(categories.get(cat_key, {}))
            merged_cat.update(cat_val)
            categories[cat_key] = merged_cat

    incoming_has_2027 = any(
        str(ev.get("start_date", "")).startswith("2027-")
        or str(ev.get("end_date", "")).startswith("2027-")
        for ev in incoming_events
    )
    if incoming_has_2027:
        merged_events: list[dict[str, Any]] = [
            dict(ev) for ev in existing_events if not ev.get("sample")
        ]
    else:
        merged_events = [dict(ev) for ev in existing_events]
    preserved_count = len(merged_events)
    by_uid: dict[str, dict[str, Any]] = {}
    by_fallback: dict[tuple[str, str], dict[str, Any]] = {}

    for ev in merged_events:
        uid = str(ev.get("uid", "")).strip()
        if uid:
            by_uid[uid] = ev
        by_fallback[_fallback_key(ev)] = ev

    stats = {"added": 0, "updated": 0, "preserved": preserved_count, "samples": 0}

    for inc in incoming_events:
        uid = str(inc.get("uid", "")).strip()
        fb_key = _fallback_key(inc)
        match = by_uid.get(uid) if uid else None
        if match is None:
            match = by_fallback.get(fb_key)

        if match is None:
            new_ev = dict(inc)
            merged_events.append(new_ev)
            if uid:
                by_uid[uid] = new_ev
            by_fallback[fb_key] = new_ev
            stats["added"] += 1
        else:
            # Update mutable feed metadata while preserving manual overrides.
            for field in ("summary", "start_date", "end_date", "url", "location"):
                if inc.get(field):
                    match[field] = inc[field]
            if not match.get("uid") and uid:
                match["uid"] = uid
                by_uid[uid] = match
            if not match.get("category") and inc.get("category"):
                match["category"] = inc["category"]
            if not match.get("disciplines") and inc.get("disciplines"):
                match["disciplines"] = list(inc["disciplines"])
            match["source"] = _merge_sources(
                match.get("source", ""), inc.get("source", "")
            )
            stats["updated"] += 1

    has_2027_event = any(
        str(ev.get("start_date", "")).startswith("2027-")
        or str(ev.get("end_date", "")).startswith("2027-")
        for ev in merged_events
    )
    if include_samples and not has_2027_event:
        for sample in SAMPLE_2027_EVENTS:
            s_uid = sample["uid"]
            s_fb = _fallback_key(sample)
            if s_uid in by_uid or s_fb in by_fallback:
                continue
            new_sample = dict(sample)
            merged_events.append(new_sample)
            by_uid[s_uid] = new_sample
            by_fallback[s_fb] = new_sample
            stats["samples"] += 1

    category_order = {"jodo": 0, "joint": 1, "iaido": 2, "kendo": 3, "other": 4}
    merged_events.sort(
        key=lambda ev: (
            str(ev.get("start_date", "")),
            str(ev.get("end_date", "")),
            category_order.get(str(ev.get("category", "")).lower(), 5),
            str(ev.get("summary", "")).lower(),
        )
    )
    return categories, merged_events, stats


def resolve_input_path(raw_path: str) -> Path:
    """Resolve an input path against CWD first, then the script directory."""
    candidate = Path(raw_path)
    if candidate.exists():
        return candidate
    script_relative = SCRIPT_DIR / raw_path
    if script_relative.exists():
        return script_relative
    return candidate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Convert .ics calendar files into events.toml without deleting "
            "past or manually added events on re-runs."
        )
    )
    parser.add_argument(
        "--ics",
        nargs="+",
        default=["nkr_iaido.ics", "nkr_jodo.ics", "nkr_kendo.ics"],
        help="Input .ics files (default: nkr_iaido.ics nkr_jodo.ics nkr_kendo.ics)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="events.toml",
        help="Output TOML file path (default: events.toml)",
    )
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Fetch latest NKR Iaido, Jodo, and Kendo .ics feeds before importing.",
    )
    parser.add_argument(
        "--no-samples",
        action="store_true",
        help="Do not seed sample 2027 events when no 2027 events exist yet.",
    )
    args = parser.parse_args(argv)

    if args.fetch:
        for fname, url in DEFAULT_FEED_URLS.items():
            dest = SCRIPT_DIR / fname
            fetch_feed(url, dest)
            print(f"Fetched {fname} from {unwrap_ical_url(url)}")

    raw_ics_events: list[dict[str, Any]] = []
    for raw_ics in args.ics:
        ics_path = resolve_input_path(raw_ics)
        if not ics_path.exists():
            print(f"Warning: ICS file not found, skipping: {ics_path}", file=sys.stderr)
            continue
        parsed = parse_ics_file(ics_path)
        raw_ics_events.extend(parsed)
        print(f"Parsed {len(parsed)} event(s) from {ics_path.name}")

    incoming = deduplicate_ics_events(raw_ics_events)

    out_path = Path(args.output)
    if not out_path.is_absolute() and not out_path.exists() and Path.cwd() != SCRIPT_DIR:
        # Keep relative default inside workspace/CWD as requested.
        pass

    existing_categories: dict[str, dict[str, Any]] = {}
    existing_events: list[dict[str, Any]] = []
    if out_path.exists():
        existing_data = load_toml_text(out_path.read_text(encoding="utf-8"))
        raw_cats = existing_data.get("categories", {})
        if isinstance(raw_cats, dict):
            existing_categories = raw_cats
        raw_events = existing_data.get("events", [])
        if isinstance(raw_events, list):
            existing_events = [ev for ev in raw_events if isinstance(ev, dict)]

    categories, merged_events, stats = merge_with_existing(
        existing_categories=existing_categories,
        existing_events=existing_events,
        incoming_events=incoming,
        include_samples=not args.no_samples,
    )

    toml_output = dump_events_toml(categories, merged_events)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(toml_output, encoding="utf-8")

    print(
        f"Wrote {len(merged_events)} total event(s) to {out_path} "
        f"(preserved={stats['preserved']}, added={stats['added']}, "
        f"updated={stats['updated']}, samples_added={stats['samples']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
