"""Shared waypoint and geometry fixtures for unit tests."""

from __future__ import annotations

# built-in imports

# third-party imports

# local imports
from src import main


def square_geometry(offset: float = 0.0) -> dict[str, object]:
    """Return a small polygon geometry for isolated unit tests."""
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [offset, 0],
                [offset + 1, 0],
                [offset + 1, 1],
                [offset, 1],
                [offset, 0],
            ]
        ],
    }


def make_input(
    label: str = "Test",
    physical_address: str | None = None,
    latitude: float | None = 45.0,
    longitude: float | None = -93.0,
    distance_seconds: int | None = 120,
    distance_miles: float | None = None,
) -> main.WaypointInput:
    """Create one validated-shape input record for a test."""
    return main.WaypointInput(
        label=label,
        physical_address=physical_address,
        latitude=latitude,
        longitude=longitude,
        distance_seconds=distance_seconds,
        distance_miles=distance_miles,
    )


def make_waypoint(
    label: str = "Test",
    provider: main.Provider = "google",
    distance_seconds: int | None = 120,
    distance_miles: float | None = None,
) -> main.Waypoint:
    """Create one resolved waypoint for a test."""
    return main.Waypoint(
        label=label,
        physical_address=None,
        lat=45.0,
        lon=-93.0,
        distance_seconds=distance_seconds,
        distance_miles=distance_miles,
        provider=provider,
    )
