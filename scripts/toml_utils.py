"""Read and write the calendar's TOML event store."""

from typing import Any

import toml


def load_toml_text(text: str) -> dict[str, Any]:
    return toml.loads(text)


def dump_events_toml(
    categories: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
    last_synced_at: str | None = None,
) -> str:
    data: dict[str, Any] = {"categories": categories, "events": events}
    if last_synced_at:
        data["last_synced_at"] = last_synced_at
    return toml.dumps(data)
