from datetime import datetime, timezone

import pytest

from agent.support_guards import add_reading_freshness
from agent.support_prompts import SUPPORT_PROMPT

NOW = datetime(2026, 12, 15, 11, 30, tzinfo=timezone.utc)


def _status(*last_read_at: str | None) -> dict:
    readings = {f"s{i}": {"value": 1, "last_read_at": value} for i, value in enumerate(last_read_at)}
    return {"devices": [{"name": "Weather Station", "readings": readings}]}


@pytest.mark.parametrize(
    ("times", "minutes", "sending"),
    [
        (("2026-12-15T13:22:00+02:00",), 8, True),  # Cairo time, 8 minutes old
        (("2026-12-15T11:00:00Z",), 30, True),  # exactly the limit
        (("2026-12-15T10:59:00+00:00",), 31, False),
        (("2026-12-14T09:00:00+02:00", "2026-12-15T13:25:00+02:00"), 5, True),  # newest sensor counts
        ((None, "not-a-date"), None, False),
    ],
)
def test_reading_freshness_is_computed_from_newest_reading(times: tuple, minutes: int | None, sending: bool) -> None:
    device = add_reading_freshness(_status(*times), now=NOW)["devices"][0]

    assert device["minutes_since_last_reading"] == minutes
    assert device["sending_readings"] is sending


def test_reading_freshness_leaves_unexpected_shapes_alone() -> None:
    assert add_reading_freshness({"error": "x"}, now=NOW) == {"error": "x"}


def test_support_prompt_uses_code_freshness_and_keeps_declined_complaints_closed() -> None:
    assert "sending_readings is true" in SUPPORT_PROMPT
    assert "Never judge reading ages from the timestamps yourself." in SUPPORT_PROMPT
    assert "مش عايز شكوى، قولي اعمل ايه" in SUPPORT_PROMPT
    assert "A refusal counts in any wording and at any step" in SUPPORT_PROMPT
