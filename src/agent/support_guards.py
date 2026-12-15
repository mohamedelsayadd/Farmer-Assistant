"""Support-flow facts computed in code: the local model misjudges reading ages from timestamps."""

from datetime import datetime, timezone
from typing import Any

# Step 6: a device counts as sending again when its newest reading is at most this old.
FRESH_READING_MINUTES = 30


def add_reading_freshness(status: Any, now: datetime | None = None) -> Any:
    """Adds sending_readings / minutes_since_last_reading per device from its newest sensor reading."""
    if not isinstance(status, dict) or not isinstance(status.get("devices"), list):
        return status
    now = now or datetime.now(timezone.utc)
    for device in status["devices"]:
        if not isinstance(device, dict):
            continue
        readings = device.get("readings")
        items = readings.values() if isinstance(readings, dict) else []
        times = [_parse_time(item.get("last_read_at")) for item in items if isinstance(item, dict)]
        times = [moment for moment in times if moment is not None]
        if not times:
            device["minutes_since_last_reading"] = None
            device["sending_readings"] = False
            continue
        minutes = max(int((now - max(times)).total_seconds() // 60), 0)
        device["minutes_since_last_reading"] = minutes
        device["sending_readings"] = minutes <= FRESH_READING_MINUTES
    return status


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
