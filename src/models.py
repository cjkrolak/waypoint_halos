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
