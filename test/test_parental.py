"""Test the pure parental control logic."""

from typing import Any

import pytest

from custom_components.experiaboxv10 import api, parental
from custom_components.experiaboxv10.parental import (
    ParentalSchedule,
    block_call,
    parse_schedules,
    schedule_exists,
    schedule_query,
    unblock_calls,
)

MAC = "02:00:00:00:00:01"


def _answer(*items: object) -> dict[str, Any]:
    """Wrap scheduleInfo entries the way getCompleteSchedules does."""
    return {"status": True, "data": {"scheduleInfo": list(items)}}


def test_api_reexports_parental_schedule() -> None:
    """Test the dataclass stays importable from the API module."""
    assert api.ParentalSchedule is parental.ParentalSchedule


@pytest.mark.parametrize(
    "response",
    [
        None,
        {},
        [],
        "",
        "text",
        5,
        {"status": False},
        {"data": None},
        {"data": "invalid"},
        {"data": []},
        {"data": {}},
        {"data": {"scheduleInfo": None}},
        {"data": {"scheduleInfo": {"ID": MAC}}},
        {"scheduleInfo": "not-a-list"},
        _answer(None, 5, "text", [], {}, {"ID": ""}, {"ID": None}, {"ID": 0}),
    ],
)
def test_parse_schedules_ignores_malformed_answers(response: object) -> None:
    """Test unusable answers yield no schedules instead of raising."""
    assert parse_schedules(response) == {}


def test_parse_schedules_reads_top_level_list() -> None:
    """Test scheduleInfo is found without a data wrapper."""
    response = {"data": "invalid", "scheduleInfo": [{"ID": MAC}]}

    assert parse_schedules(response) == {
        MAC: ParentalSchedule(scheduled=False, blocked=False)
    }


def test_parse_schedules_upper_cases_mac_and_keeps_last_duplicate() -> None:
    """Test MACs are normalised and a later entry replaces an earlier one."""
    response = _answer(
        {"ID": "02:00:00:00:00:0a", "value": "Disable"},
        {"ID": "02:00:00:00:00:0A", "value": "Enable"},
    )

    schedules = parse_schedules(response)

    assert list(schedules) == ["02:00:00:00:00:0A"]
    assert schedules["02:00:00:00:00:0A"].blocked is False


@pytest.mark.parametrize(
    ("value", "override", "blocked"),
    [
        ("Disable", "", True),
        ("Enable", "Disable", True),
        ("DISABLE", "Enable", True),
        ("Enable", "Enable", False),
        (None, None, False),
        (0, ["Disable"], False),
    ],
)
def test_parse_schedules_blocked_state(
    value: object, override: object, blocked: bool
) -> None:
    """Test either field reading Disable marks the device as blocked."""
    item = {"ID": MAC, "value": value, "override": override}

    schedule = parse_schedules(_answer(item))[MAC]

    assert schedule.blocked is blocked
    assert (schedule.value, schedule.override) == (value, override)


@pytest.mark.parametrize("rules", [None, [], "Mon", {"day": "Mon"}, 1])
def test_parse_schedules_without_usable_rules(rules: object) -> None:
    """Test a missing or non-list rule set counts as not scheduled."""
    schedule = parse_schedules(_answer({"ID": MAC, "schedule": rules}))[MAC]

    assert schedule.scheduled is False
    assert schedule.rules == []


def test_parse_schedules_accepts_non_string_mac():
    """A non-string ID must not fail the whole schedule fetch."""
    assert list(parse_schedules(_answer({"ID": 5}))) == ["5"]


@pytest.mark.parametrize(
    ("response", "exists"),
    [
        (None, False),
        ([], False),
        ("text", False),
        ({}, False),
        ({"status": False}, False),
        ({"status": None}, False),
        ({"status": {}}, False),
        ({"status": True}, True),
        ({"status": {"ID": MAC}}, True),
        # Only truthiness is checked.
        ({"status": "false"}, True),
    ],
)
def test_schedule_exists(response: object, exists: bool) -> None:
    """Test which getSchedule answers count as an existing schedule."""
    assert schedule_exists(response) is exists


def test_block_and_unblock_payloads() -> None:
    """Test the Scheduler requests built for each action."""
    query = {"type": "ToD", "ID": MAC}
    assert schedule_query(MAC) == query
    assert block_call(MAC, True) == (
        "overrideSchedule",
        {**query, "override": "Disable"},
    )
    assert block_call(MAC, False) == (
        "addSchedule",
        {
            "type": "ToD",
            "info": {
                "base": "Weekly",
                "def": "Enable",
                "ID": MAC,
                "schedule": [],
                "enable": True,
                "override": "Disable",
            },
        },
    )
    assert unblock_calls(MAC) == (
        ("overrideSchedule", {**query, "override": "Enable"}),
        ("removeSchedules", {"type": "ToD", "ID": [MAC]}),
    )
