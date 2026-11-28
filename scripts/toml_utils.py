"""Read and write the calendar's TOML event store."""

from typing import Any

import toml


def load_toml_text(text: str) -> dict[str, Any]:
    return toml.loads(text)


def dump_events_toml(
    categories: dict[str, dict[str, Any]], events: list[dict[str, Any]]
) -> str:
    return toml.dumps({"categories": categories, "events": events})
