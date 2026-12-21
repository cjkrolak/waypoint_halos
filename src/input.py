"""Read and validate waypoint CSV input."""

from __future__ import annotations

# built-in imports
import csv
import io
import math
from pathlib import Path
from typing import Any

# third-party imports

# local imports
from .models import WaypointInput

INPUT_FILE = Path("data/waypoints.csv")
REQUIRED_COLUMNS = {
    "label",
    "physical_address",
    "latitude",
    "longitude",
    "distance_seconds",
    "distance_miles",
}


def _validate_coordinates(
    latitude: Any,
    longitude: Any,
    waypoint_label: str,
) -> tuple[float, float]:
    """Convert and validate one latitude/longitude pair."""
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Invalid latitude or longitude for {waypoint_label}"
        ) from error

    if not math.isfinite(lat) or not -90 <= lat <= 90:
        raise ValueError(f"Latitude is out of range for {waypoint_label}")
    if not math.isfinite(lon) or not -180 <= lon <= 180:
        raise ValueError(f"Longitude is out of range for {waypoint_label}")
    return lat, lon


def _parse_optional_float(
    value: str | None,
    field_name: str,
    row_number: int,
) -> float | None:
    """Parse an optional CSV number and reject non-finite values."""
    if value is None or not value.strip():
        return None
    try:
        result = float(value)
    except ValueError as error:
        raise ValueError(
            f"Invalid {field_name} on input row {row_number}"
        ) from error
    if not math.isfinite(result):
        raise ValueError(f"Invalid {field_name} on input row {row_number}")
    return result


def _parse_waypoint_row(
    row: dict[str, str | None],
    row_number: int,
) -> WaypointInput:
    """Validate and convert one row from the waypoint CSV."""
    label = (row.get("label") or "").strip()
    address = (row.get("physical_address") or "").strip() or None
    latitude_text = (row.get("latitude") or "").strip()
    longitude_text = (row.get("longitude") or "").strip()
    seconds_text = (row.get("distance_seconds") or "").strip()
    miles_text = (row.get("distance_miles") or "").strip()
    if not label:
        raise ValueError(f"Missing label on input row {row_number}")

    has_latitude = bool(latitude_text)
    has_longitude = bool(longitude_text)
    if has_latitude != has_longitude:
        raise ValueError(
            f"Both latitude and longitude are required on input row {row_number}"
        )
    has_coordinates = has_latitude and has_longitude
    if bool(address) == has_coordinates:
        raise ValueError(
            f"Enter either physical_address or latitude and longitude "
            f"on input row {row_number}"
        )

    if bool(seconds_text) == bool(miles_text):
        raise ValueError(
            f"Enter exactly one of distance_seconds or distance_miles "
            f"on input row {row_number}"
        )
    if seconds_text:
        try:
            seconds = int(seconds_text)
        except ValueError as error:
            raise ValueError(
                f"Invalid distance_seconds on input row {row_number}"
            ) from error
        if seconds <= 0:
            raise ValueError(
                f"distance_seconds must be positive on input row {row_number}"
            )
        miles = None
    else:
        seconds = None
        miles = _parse_optional_float(
            miles_text,
            "distance_miles",
            row_number,
        )
        if miles is None or miles <= 0:
            raise ValueError(
                f"distance_miles must be positive on input row {row_number}"
            )

    latitude = _parse_optional_float(
        latitude_text,
        "latitude",
        row_number,
    )
    longitude = _parse_optional_float(
        longitude_text,
        "longitude",
        row_number,
    )
    if latitude is not None and longitude is not None:
        latitude, longitude = _validate_coordinates(
            latitude,
            longitude,
            label,
        )

    return WaypointInput(
        label=label,
        physical_address=address,
        latitude=latitude,
        longitude=longitude,
        distance_seconds=seconds,
        distance_miles=miles,
        waypoint_type=(row.get("waypoint_type") or "").strip(),
    )


def load_waypoints(
    input_path: Path = INPUT_FILE,
    debug: bool = False,
    include_types: frozenset[str] = frozenset(),
    exclude_types: frozenset[str] = frozenset(),
) -> list[WaypointInput]:
    """Read and validate the selected rows of the user's waypoint CSV file."""
    if not input_path.is_file():
        raise FileNotFoundError(
            f"Input file not found: {input_path}. Copy "
            "data/waypoints.example.csv to data/waypoints.csv and edit it."
        )

    data = input_path.read_bytes()
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = data.decode("cp1252")
        except UnicodeDecodeError as error:
            raise ValueError(
                f"Unable to decode input file {input_path}; "
                "save it as UTF-8 or Windows-1252."
            ) from error

    with io.StringIO(content, newline="") as input_file:
        reader = csv.DictReader(input_file)
        if not reader.fieldnames:
            raise ValueError(f"Input file has no header: {input_path}")
        missing_columns = REQUIRED_COLUMNS.difference(reader.fieldnames)
        if missing_columns:
            missing = ", ".join(sorted(missing_columns))
            raise ValueError(f"Input file is missing required columns: {missing}")

        waypoints = []
        has_rows = False
        for row_number, row in enumerate(reader, start=2):
            has_rows = True
            if debug:
                print(f"Input row {row_number}: {row}")
            waypoint_type = (row.get("waypoint_type") or "").strip()
            if (include_types and waypoint_type not in include_types) or (
                waypoint_type in exclude_types
            ):
                if debug:
                    print(f"Skipped row {row_number}: waypoint type filter")
                continue
            waypoint = _parse_waypoint_row(row, row_number)
            if debug:
                print(f"Parsed row {row_number}: {waypoint}")
            waypoints.append(waypoint)

    if not waypoints:
        if has_rows:
            raise ValueError(f"No waypoint rows match the type filters: {input_path}")
        raise ValueError(f"Input file contains no waypoint rows: {input_path}")
    return waypoints
