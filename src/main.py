"""Generate and export isochrones for waypoints loaded from a CSV file."""

from __future__ import annotations

# built-in imports
import os
import random
import time
from pathlib import Path
from typing import Any

# third-party imports
import requests
from shapely.geometry import GeometryCollection, mapping, shape
from shapely.ops import unary_union

# local imports
from .config import (
    CONFIG_FILE,
    _get_api_key,
    _get_debug,
    _get_path,
    _get_provider,
    _get_type_filter,
    _load_config,
)
from .exports import (
    _coords_to_kml_ring,
    _geometry_to_kml_placemark,
    write_geojson,
    write_kml,
)
from .input import (
    INPUT_FILE,
    REQUIRED_COLUMNS,
    _parse_optional_float,
    _parse_waypoint_row,
    _validate_coordinates,
    load_waypoints,
)
from .models import Provider, Waypoint, WaypointInput

GOOGLE_GEOCODING_URL = "https://maps.googleapis.com/maps/api/geocode/json"
GOOGLE_ISOCHRONE_URL = (
    "https://isochrones.googleapis.com/v1/isochrones:generate"
)
ORS_GEOCODING_URL = "https://api.openrouteservice.org/geocode/search"
ORS_ISOCHRONE_URL = (
    "https://api.openrouteservice.org/v2/isochrones/driving-car"
)
DEFAULT_SECONDS = 120
METERS_PER_MILE = 1609.344
REQUEST_TIMEOUT_SECONDS = 30
REQUEST_DELAY_SECONDS = 0.2
GOOGLE_ISOCHRONE_MAX_ATTEMPTS = 4


def _post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    retry_transient: bool = False,
) -> dict[str, Any]:
    """Post JSON to an isochrone API and return its decoded response."""
    max_attempts = GOOGLE_ISOCHRONE_MAX_ATTEMPTS if retry_transient else 1
    for attempt in range(max_attempts):
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        status = response.status_code
        if not (
            attempt + 1 < max_attempts
            and isinstance(status, int)
            and (status == 429 or 500 <= status < 600)
        ):
            break
        time.sleep(2**attempt + random.uniform(0, 1))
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
        geometry = isochrone.get("geoJson")
        if isinstance(geometry, dict):
            return geometry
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
    data = _post_json(
        GOOGLE_ISOCHRONE_URL, headers, payload, retry_transient=True
    )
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


def main() -> None:
    """Load waypoint input, request isochrones, and write GeoJSON and KML."""
    settings = _load_config(os.environ)
    input_path = _get_path(settings, "INPUT_FILE", INPUT_FILE)
    output_dir = _get_path(settings, "OUTPUT_DIR", Path("output"))
    debug = _get_debug(settings)
    include_types = _get_type_filter(settings, "WAYPOINT_TYPES_INCLUDE")
    exclude_types = _get_type_filter(settings, "WAYPOINT_TYPES_EXCLUDE")
    waypoint_inputs = load_waypoints(
        input_path, debug=debug, include_types=include_types,
        exclude_types=exclude_types,
    )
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
