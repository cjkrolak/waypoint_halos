"""Generate and export isochrones for waypoints loaded from a CSV file."""

from __future__ import annotations

# built-in imports
import configparser
import csv
import io
import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from xml.sax.saxutils import escape

# third-party imports
import requests
from shapely.geometry import GeometryCollection, mapping, shape
from shapely.ops import unary_union

# local imports

Provider = Literal["google", "ors"]

GOOGLE_GEOCODING_URL = "https://maps.googleapis.com/maps/api/geocode/json"
GOOGLE_ISOCHRONE_URL = (
    "https://isochrones.googleapis.com/v1/isochrones:generate"
)
ORS_GEOCODING_URL = "https://api.openrouteservice.org/geocode/search"
ORS_ISOCHRONE_URL = (
    "https://api.openrouteservice.org/v2/isochrones/driving-car"
)
INPUT_FILE = Path("data/waypoints.csv")
CONFIG_FILE = Path("config.ini")
DEFAULT_SECONDS = 120
METERS_PER_MILE = 1609.344
REQUEST_TIMEOUT_SECONDS = 30
REQUEST_DELAY_SECONDS = 0.2
REQUIRED_COLUMNS = {
    "label",
    "physical_address",
    "latitude",
    "longitude",
    "distance_seconds",
    "distance_miles",
}


@dataclass(frozen=True)
class WaypointInput:
    """A waypoint record as entered in the input CSV."""

    label: str
    physical_address: str | None
    latitude: float | None
    longitude: float | None
    distance_seconds: int | None
    distance_miles: float | None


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


def _post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Post JSON to an isochrone API and return its decoded response."""
    response = requests.post(
        url,
        headers=headers,
        json=payload,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    try:
        response.raise_for_status()
    except requests.exceptions.HTTPError as error:
        try:
            body = response.json()
        except ValueError:
            body = None
        details = body.get("error") if isinstance(body, dict) else None
        if isinstance(details, dict):
            details = ": ".join(
                str(details[field])
                for field in ("status", "message")
                if isinstance(details.get(field), str)
            )
        if not isinstance(details, str) or not details:
            details = response.text
        details = details or ""
        message = str(error)
        for header in ("X-Goog-Api-Key", "Authorization"):
            secret = headers.get(header)
            if secret:
                message = message.replace(secret, "[redacted]")
                details = details.replace(secret, "[redacted]")
        if details:
            message += f". Provider response: {details[:2000]}"
        raise requests.exceptions.HTTPError(
            message, response=response, request=error.request
        ) from None
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Isochrone API response must be a JSON object")
    return data


def _get_json(
    url: str,
    headers: dict[str, str],
    params: dict[str, str],
) -> dict[str, Any]:
    """Get JSON from a geocoding API and return its decoded response."""
    response = requests.get(
        url,
        headers=headers,
        params=params,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Geocoding API response must be a JSON object")
    return data


def _google_geometry_from_response(
    data: dict[str, Any],
    waypoint_label: str,
) -> dict[str, Any]:
    """Extract a geometry from supported Google API response shapes."""
    geometry = data.get("geometry")
    if isinstance(geometry, dict):
        return geometry

    isochrone = data.get("isochrone")
    if isinstance(isochrone, dict):
        geometry = isochrone.get("geometry")
        if isinstance(geometry, dict):
            return geometry

    polygon = data.get("polygon")
    if isinstance(polygon, dict):
        return polygon

    raise ValueError(
        f"Unexpected Isochrones API response keys for {waypoint_label}: "
        f"{list(data.keys())}"
    )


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
    )


def load_waypoints(
    input_path: Path = INPUT_FILE,
    debug: bool = False,
) -> list[WaypointInput]:
    """Read and validate the user's waypoint CSV file."""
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
        for row_number, row in enumerate(reader, start=2):
            if debug:
                print(f"Input row {row_number}: {row}")
            waypoint = _parse_waypoint_row(row, row_number)
            if debug:
                print(f"Parsed row {row_number}: {waypoint}")
            waypoints.append(waypoint)

    if not waypoints:
        raise ValueError(f"Input file contains no waypoint rows: {input_path}")
    return waypoints


def fetch_google_geocode(
    address: str,
    api_key: str,
    waypoint_label: str,
) -> tuple[float, float]:
    """Resolve an address to coordinates using Google's Geocoding API."""
    data = _get_json(
        GOOGLE_GEOCODING_URL,
        {},
        {"address": address, "key": api_key},
    )
    results = data.get("results")
    if data.get("status") != "OK" or not isinstance(results, list) or not results:
        status = data.get("status", "unknown response")
        message = f"Google geocoding failed for {waypoint_label}: {status}"
        detail = data.get("error_message")
        if isinstance(detail, str) and detail.strip():
            if api_key:
                detail = detail.replace(api_key, "[REDACTED]")
            message += f" — {detail}"
        raise ValueError(message)
    location = results[0].get("geometry", {}).get("location", {})
    return _validate_coordinates(
        location.get("lat"),
        location.get("lng"),
        waypoint_label,
    )


def fetch_ors_geocode(
    address: str,
    api_key: str,
    waypoint_label: str,
) -> tuple[float, float]:
    """Resolve an address to coordinates using openrouteservice geocoding."""
    data = _get_json(
        ORS_GEOCODING_URL,
        {"Authorization": api_key},
        {"text": address, "size": "1"},
    )
    features = data.get("features")
    if not isinstance(features, list) or not features:
        raise ValueError(f"ORS geocoding found no result for {waypoint_label}")
    geometry = features[0].get("geometry", {})
    coordinates = geometry.get("coordinates", [])
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise ValueError(
            "ORS geocoding returned invalid coordinates for "
            f"{waypoint_label}"
        )
    return _validate_coordinates(
        coordinates[1],
        coordinates[0],
        waypoint_label,
    )


def _provider_for_waypoint(
    waypoint: WaypointInput,
    default_provider: Provider,
) -> Provider:
    """Select ORS for distance ranges and the configured provider otherwise."""
    return "ors" if waypoint.distance_miles is not None else default_provider


def resolve_waypoint(
    waypoint_input: WaypointInput,
    provider: Provider,
    api_key: str,
) -> Waypoint:
    """Resolve address-only input and return a routing-ready waypoint."""
    if waypoint_input.latitude is not None and waypoint_input.longitude is not None:
        latitude, longitude = _validate_coordinates(
            waypoint_input.latitude,
            waypoint_input.longitude,
            waypoint_input.label,
        )
    elif waypoint_input.physical_address:
        geocoder = fetch_google_geocode if provider == "google" else fetch_ors_geocode
        latitude, longitude = geocoder(
            waypoint_input.physical_address,
            api_key,
            waypoint_input.label,
        )
    else:
        raise ValueError(
            f"Waypoint {waypoint_input.label} has no address or coordinates"
        )

    return Waypoint(
        label=waypoint_input.label,
        physical_address=waypoint_input.physical_address,
        lat=latitude,
        lon=longitude,
        distance_seconds=waypoint_input.distance_seconds,
        distance_miles=waypoint_input.distance_miles,
        provider=provider,
    )


def fetch_google_isochrone(
    waypoint: Waypoint,
    api_key: str,
    traffic_aware: bool = False,
    smooth: bool = True,
) -> dict[str, Any]:
    """Fetch one time-based driving isochrone from Google's API."""
    if waypoint.distance_seconds is None:
        raise ValueError("Google isochrones require distance_seconds")
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
    }
    payload: dict[str, Any] = {
        "location": {
            "latitude": waypoint.lat,
            "longitude": waypoint.lon,
        },
        "travelMode": "DRIVE",
        "travelDuration": f"{waypoint.distance_seconds}s",
        "travelDirection": "FROM",
        "routingPreference": (
            "TRAFFIC_AWARE" if traffic_aware else "TRAFFIC_UNAWARE"
        ),
        "enableSmoothing": smooth,
    }
    data = _post_json(GOOGLE_ISOCHRONE_URL, headers, payload)
    return _google_geometry_from_response(data, waypoint.label)


def fetch_ors_isochrone(
    waypoint: Waypoint,
    api_key: str,
) -> dict[str, Any]:
    """Fetch one time- or distance-based driving isochrone from ORS."""
    if waypoint.distance_seconds is not None:
        distance_range = waypoint.distance_seconds
        range_type = "time"
    elif waypoint.distance_miles is not None:
        distance_range = waypoint.distance_miles * METERS_PER_MILE
        range_type = "distance"
    else:
        raise ValueError(f"No distance limit supplied for {waypoint.label}")

    headers = {
        "Authorization": api_key,
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "locations": [[waypoint.lon, waypoint.lat]],
        "range": [distance_range],
        "range_type": range_type,
        "attributes": ["area", "reachfactor"],
    }
    data = _post_json(ORS_ISOCHRONE_URL, headers, payload)
    features = data.get("features")
    if not isinstance(features, list) or not features:
        raise ValueError(f"No polygon returned by ORS for {waypoint.label}")

    geometry = features[0].get("geometry")
    if not isinstance(geometry, dict):
        raise ValueError(f"No valid geometry returned by ORS for {waypoint.label}")
    return geometry


def fetch_isochrone(
    waypoint: Waypoint,
    api_key: str,
    traffic_aware: bool = False,
) -> dict[str, Any]:
    """Fetch one waypoint's isochrone from its selected provider."""
    if waypoint.provider == "google":
        return fetch_google_isochrone(
            waypoint,
            api_key,
            traffic_aware=traffic_aware,
        )
    return fetch_ors_isochrone(waypoint, api_key)


def _range_label(waypoint: Waypoint) -> str:
    """Format the configured limit for display in feature names."""
    if waypoint.distance_seconds is not None:
        return f"{waypoint.distance_seconds} seconds"
    if waypoint.distance_miles is not None:
        return f"{waypoint.distance_miles:g} miles"
    raise ValueError(f"No distance limit supplied for {waypoint.label}")


def _make_halo_feature(
    waypoint: Waypoint,
    geometry: dict[str, Any],
) -> dict[str, Any]:
    """Convert a GeoJSON geometry into a normalized halo feature."""
    polygon = shape(geometry)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    return {
        "type": "Feature",
        "properties": {
            "name": f"{waypoint.label} ({_range_label(waypoint)} drive)",
            "waypoint": waypoint.label,
            "physical_address": waypoint.physical_address,
            "latitude": waypoint.lat,
            "longitude": waypoint.lon,
            "distance_seconds": waypoint.distance_seconds,
            "distance_miles": waypoint.distance_miles,
            "provider": waypoint.provider,
            "kind": "halo",
        },
        "geometry": mapping(polygon),
    }


def build_features(
    waypoints: list[Waypoint],
    api_keys: dict[Provider, str],
    include_union: bool = True,
    traffic_aware: bool = False,
    request_delay: float = REQUEST_DELAY_SECONDS,
    debug: bool = False,
) -> list[dict[str, Any]]:
    """Fetch waypoint isochrones and optionally append combined coverage."""
    features: list[dict[str, Any]] = []
    geometries = []
    for index, waypoint in enumerate(waypoints):
        if debug:
            print(f"Requesting isochrone for {waypoint.label}: {waypoint.provider}")
        geometry = fetch_isochrone(
            waypoint,
            api_keys[waypoint.provider],
            traffic_aware=traffic_aware,
        )
        feature = _make_halo_feature(waypoint, geometry)
        features.append(feature)
        geometries.append(shape(feature["geometry"]))
        if index < len(waypoints) - 1 and request_delay > 0:
            time.sleep(request_delay)

    if include_union and geometries:
        combined = unary_union(GeometryCollection(geometries))
        if not combined.is_empty:
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "name": "Combined Coverage",
                        "kind": "union",
                    },
                    "geometry": mapping(combined),
                }
            )
    return features


def write_geojson(
    features: list[dict[str, Any]],
    output_path: Path,
) -> None:
    """Write features as a formatted GeoJSON FeatureCollection."""
    collection = {"type": "FeatureCollection", "features": features}
    output_path.write_text(
        json.dumps(collection, indent=2),
        encoding="utf-8",
    )


def _coords_to_kml_ring(coords: list[list[float]]) -> str:
    """Format GeoJSON longitude/latitude pairs for KML coordinates."""
    return " ".join(f"{lon},{lat},0" for lon, lat, *_ in coords)


def _geometry_to_kml_placemark(
    name: str,
    geometry: dict[str, Any],
    style_id: str,
) -> str:
    """Convert a Polygon or MultiPolygon geometry into a KML placemark."""

    def polygon_xml(rings: list[list[list[float]]]) -> str:
        """Render one polygon, including any interior rings."""
        outer = _coords_to_kml_ring(rings[0])
        inner_parts = [
            "<innerBoundaryIs><LinearRing><coordinates>"
            f"{_coords_to_kml_ring(ring)}"
            "</coordinates></LinearRing></innerBoundaryIs>"
            for ring in rings[1:]
        ]
        return (
            "<Polygon><tessellate>1</tessellate>"
            "<outerBoundaryIs><LinearRing><coordinates>"
            f"{outer}</coordinates></LinearRing></outerBoundaryIs>"
            f"{''.join(inner_parts)}</Polygon>"
        )

    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates", [])
    if geometry_type == "Polygon":
        body = polygon_xml(coordinates)
    elif geometry_type == "MultiPolygon":
        polygons = "".join(polygon_xml(rings) for rings in coordinates)
        body = f"<MultiGeometry>{polygons}</MultiGeometry>"
    else:
        return ""

    return (
        "<Placemark>"
        f"<name>{escape(name)}</name>"
        f"<styleUrl>#{style_id}</styleUrl>"
        f"{body}</Placemark>"
    )


def write_kml(
    waypoints: list[Waypoint],
    features: list[dict[str, Any]],
    output_path: Path,
) -> None:
    """Write waypoint pins and polygon features to a KML document."""
    halo_style = (
        '<Style id="haloStyle">'
        "<LineStyle><color>ff0088cc</color><width>2</width></LineStyle>"
        "<PolyStyle><color>5500aaff</color><fill>1</fill><outline>1</outline>"
        "</PolyStyle></Style>"
    )
    union_style = (
        '<Style id="unionStyle">'
        "<LineStyle><color>ff225522</color><width>3</width></LineStyle>"
        "<PolyStyle><color>2222aa22</color><fill>1</fill><outline>1</outline>"
        "</PolyStyle></Style>"
    )
    pin_style = (
        '<Style id="pinStyle"><IconStyle><scale>1.1</scale></IconStyle></Style>'
    )
    placemarks = [
        "<Placemark>"
        f"<name>{escape(waypoint.label)}</name>"
        "<styleUrl>#pinStyle</styleUrl>"
        f"<Point><coordinates>{waypoint.lon},{waypoint.lat},0</coordinates>"
        "</Point></Placemark>"
        for waypoint in waypoints
    ]
    for feature in features:
        properties = feature.get("properties", {})
        name = properties.get("name", "Isochrone")
        style_id = (
            "unionStyle" if properties.get("kind") == "union" else "haloStyle"
        )
        placemark = _geometry_to_kml_placemark(
            name,
            feature["geometry"],
            style_id,
        )
        if placemark:
            placemarks.append(placemark)

    kml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2">\n'
        "<Document>\n"
        "<name>Waypoint Isochrones</name>\n"
        f"{halo_style}\n{union_style}\n{pin_style}\n"
        + "\n".join(placemarks)
        + "\n</Document>\n</kml>\n"
    )
    output_path.write_text(kml, encoding="utf-8")


def _load_config(
    environment: dict[str, str],
    config_path: Path = CONFIG_FILE,
) -> dict[str, str]:
    """Overlay optional INI settings on the environment."""
    settings = dict(environment)
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str.upper
    try:
        with config_path.open(encoding="utf-8") as config_file:
            parser.read_file(config_file)
    except FileNotFoundError:
        return settings

    if parser.sections() != ["waypoint_halos.configuration"]:
        raise ValueError(
            f"{config_path} must contain a [waypoint_halos.configuration] section"
        )
    allowed = {
        "ISOCHRONE_PROVIDER",
        "GOOGLE_MAPS_API_KEY",
        "ORS_API_KEY",
        "INPUT_FILE",
        "OUTPUT_DIR",
        "DEBUG",
    }
    for name, value in parser.items("waypoint_halos.configuration"):
        if name not in allowed:
            raise ValueError(f"Unknown configuration setting: {name}")
        settings[name] = value
    return settings


def _get_path(settings: dict[str, str], name: str, default: Path) -> Path:
    """Read a configured path, rejecting empty values."""
    if name not in settings:
        return default
    value = settings[name].strip()
    if not value:
        raise ValueError(f"{name} must not be empty")
    return Path(value)


def _get_provider(environment: dict[str, str]) -> Provider:
    """Read and validate the provider setting from a configuration mapping."""
    provider = environment.get("ISOCHRONE_PROVIDER", "google").strip().lower()
    if provider not in ("google", "ors"):
        raise ValueError(
            "ISOCHRONE_PROVIDER must be either 'google' or 'ors'"
        )
    return provider


def _get_debug(settings: dict[str, str]) -> bool:
    """Read the optional debug flag using INI boolean values."""
    value = settings.get("DEBUG", "false").strip().lower()
    if value not in configparser.ConfigParser.BOOLEAN_STATES:
        raise ValueError("DEBUG must be a boolean (true/false, yes/no, on/off, 1/0)")
    return configparser.ConfigParser.BOOLEAN_STATES[value]


def _get_api_key(provider: Provider, environment: dict[str, str]) -> str:
    """Read the selected provider's API key or raise an actionable error."""
    variable = "GOOGLE_MAPS_API_KEY" if provider == "google" else "ORS_API_KEY"
    api_key = environment.get(variable)
    if not api_key or not api_key.strip():
        raise ValueError(f"Set {variable} in config.ini or the environment")
    return api_key


def main() -> None:
    """Load waypoint input, request isochrones, and write GeoJSON and KML."""
    settings = _load_config(os.environ)
    input_path = _get_path(settings, "INPUT_FILE", INPUT_FILE)
    output_dir = _get_path(settings, "OUTPUT_DIR", Path("output"))
    debug = _get_debug(settings)
    waypoint_inputs = load_waypoints(input_path, debug=debug)
    default_provider = _get_provider(settings)
    providers = {
        _provider_for_waypoint(waypoint, default_provider)
        for waypoint in waypoint_inputs
    }
    api_keys = {
        provider: _get_api_key(provider, settings)
        for provider in providers
    }
    waypoints = []
    for waypoint in waypoint_inputs:
        provider = _provider_for_waypoint(waypoint, default_provider)
        if debug:
            print(f"Resolving waypoint {waypoint.label} with {provider}")
        resolved = resolve_waypoint(
            waypoint,
            provider,
            api_keys[provider],
        )
        if debug:
            print(f"Resolved waypoint: {resolved}")
        waypoints.append(resolved)
    features = build_features(waypoints, api_keys, debug=debug)

    output_dir.mkdir(parents=True, exist_ok=True)
    write_geojson(features, output_dir / "isochrones.geojson")
    write_kml(waypoints, features, output_dir / "isochrones.kml")
    print(f"Wrote {len(features)} features to {output_dir.resolve()}")


if __name__ == "__main__":
    main()
