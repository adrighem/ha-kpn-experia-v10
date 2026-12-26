"""Parental control (ToD) schedules: read router answers, build requests.

Pure logic: no requests, no caching and no Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# One call on the router's Scheduler service: (method, parameters).
SchedulerCall = tuple[str, dict[str, Any]]
_SCHEDULE_TYPE = "ToD"


@dataclass(frozen=True)
class ParentalSchedule:
    """Class representing parental control schedule info."""

    scheduled: bool
    blocked: bool
    rules: list[dict[str, Any]] = field(default_factory=list)
    override: str | None = None
    value: str | None = None


def _parse_schedule(item: dict[str, Any]) -> ParentalSchedule:
    """Interpret one scheduleInfo entry."""
    rules = item.get("schedule")
    value = str(item.get("value", "")).lower()
    override = str(item.get("override", "")).lower()
    return ParentalSchedule(
        scheduled=bool(isinstance(rules, list) and rules),
        blocked=value == "disable" or override == "disable",
        rules=rules if isinstance(rules, list) else [],
        override=item.get("override"),
        value=item.get("value"),
    )


def parse_schedules(response: object) -> dict[str, ParentalSchedule]:
    """Return schedules by upper-case MAC from a getCompleteSchedules answer."""
    if not isinstance(response, dict):
        return {}

    # scheduleInfo is normally nested in "data", but may sit at the top level.
    data = response.get("data")
    if not isinstance(data, dict):
        data = response

    schedule_list = data.get("scheduleInfo")
    if not isinstance(schedule_list, list):
        return {}

    return {
        str(item["ID"]).upper(): _parse_schedule(item)
        for item in schedule_list
        if isinstance(item, dict) and item.get("ID")
    }


def schedule_query(mac: str) -> dict[str, Any]:
    """Return the getSchedule parameters for a device."""
    return {"type": _SCHEDULE_TYPE, "ID": mac}


def schedule_exists(response: object) -> bool:
    """Return true when a getSchedule answer reports a stored schedule."""
    return isinstance(response, dict) and bool(response.get("status"))


def _override_call(mac: str, override: str) -> SchedulerCall:
    """Return the call that overrides an existing schedule."""
    return "overrideSchedule", {**schedule_query(mac), "override": override}


def block_call(mac: str, exists: bool) -> SchedulerCall:
    """Return the call that blocks a device, with or without a schedule."""
    if exists:
        return _override_call(mac, "Disable")
    info = {
        "base": "Weekly",
        "def": "Enable",
        "ID": mac,
        "schedule": [],
        "enable": True,
        "override": "Disable",
    }
    return "addSchedule", {"type": _SCHEDULE_TYPE, "info": info}


def unblock_calls(mac: str) -> tuple[SchedulerCall, ...]:
    """Return the calls, in order, that unblock a device."""
    return (
        _override_call(mac, "Enable"),
        ("removeSchedules", {"type": _SCHEDULE_TYPE, "ID": [mac]}),
    )
