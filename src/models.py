"""Waypoint records shared by input, routing, and export code."""

from __future__ import annotations

# built-in imports
from dataclasses import dataclass
from typing import Literal

# third-party imports

# local imports

Provider = Literal["google", "ors"]


@dataclass(frozen=True)
class WaypointInput:
    """A waypoint record as entered in the input CSV."""

    label: str
    physical_address: str | None
    latitude: float | None
    longitude: float | None
    distance_seconds: int | None
    distance_miles: float | None
    waypoint_type: str = ""


@dataclass(frozen=True)
class Waypoint:
    """A validated waypoint with coordinates resolved for routing."""

    label: str
    physical_address: str | None
    lat: float
    lon: float
    distance_seconds: int | None
    distance_miles: float | None
    provider: Provider
    waypoint_type: str = ""


def waypoint_output_label(waypoint: Waypoint) -> str:
    """Format a waypoint label with its driving time or distance."""
    if waypoint.distance_seconds is not None:
        seconds = waypoint.distance_seconds
        unit = "second" if seconds == 1 else "seconds"
        limit = f"{seconds} {unit}"
    elif waypoint.distance_miles is not None:
        miles = str(waypoint.distance_miles).removesuffix(".0")
        limit = f"{miles} mile"
    else:
        raise ValueError(f"No distance limit supplied for {waypoint.label}")
    return f"{waypoint.label} ({limit} drive)"
