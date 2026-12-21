"""Write isochrone features as GeoJSON and KML."""

from __future__ import annotations

# built-in imports
import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

# third-party imports

# local imports
from .models import Waypoint, waypoint_output_label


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
        f"<name>{escape(waypoint_output_label(waypoint))}</name>"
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
