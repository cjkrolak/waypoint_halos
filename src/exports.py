"""Write isochrone features as GeoJSON and KML."""

from __future__ import annotations

# built-in imports
import colorsys
import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

# third-party imports

# local imports
from .models import Waypoint, waypoint_output_label


def _halo_colors(features: list[dict[str, Any]]) -> dict[str, str]:
    """Assign a distinct RGB color to each halo type in sorted order."""
    types = sorted({
        feature.get("properties", {}).get("waypoint_type", "")
        for feature in features
        if feature.get("properties", {}).get("kind") != "union"
    })
    if types == [""]:
        return {"": "ffaa00"}
    colors = {}
    used_colors = set()
    for index, waypoint_type in enumerate(types):
        red, green, blue = colorsys.hsv_to_rgb(index / len(types), 0.8, 0.9)
        color = (
            f"{round(red * 255):02x}{round(green * 255):02x}"
            f"{round(blue * 255):02x}"
        )
        while color in used_colors:
            color = f"{(int(color, 16) + 1) % 0x1000000:06x}"
        colors[waypoint_type] = color
        used_colors.add(color)
    return colors


def write_geojson(
    features: list[dict[str, Any]],
    output_path: Path,
) -> None:
    """Write features as a formatted GeoJSON FeatureCollection."""
    colors = _halo_colors(features)
    styled_features = []
    for feature in features:
        properties = feature.get("properties", {})
        if properties.get("kind") == "halo":
            color = f"#{colors[properties.get('waypoint_type', '')]}"
            properties = {
                **properties,
                "fill": color,
                "fill-opacity": 1 / 3,
                "stroke": color,
                "stroke-opacity": 1,
                "stroke-width": 2,
            }
            feature = {**feature, "properties": properties}
        styled_features.append(feature)
    collection = {"type": "FeatureCollection", "features": styled_features}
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
    colors = _halo_colors(features)
    style_ids = {
        waypoint_type: f"haloStyle{index}"
        for index, waypoint_type in enumerate(colors)
    }
    halo_styles = []
    for waypoint_type, rgb in colors.items():
        bgr = rgb[4:6] + rgb[2:4] + rgb[0:2]
        halo_styles.append(
            f'<Style id="{style_ids[waypoint_type]}">'
            f"<LineStyle><color>ff{bgr}</color><width>2</width></LineStyle>"
            f"<PolyStyle><color>55{bgr}</color><fill>1</fill>"
            "<outline>1</outline></PolyStyle></Style>"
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
            "unionStyle"
            if properties.get("kind") == "union"
            else style_ids[properties.get("waypoint_type", "")]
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
        f"{''.join(halo_styles)}\n{union_style}\n{pin_style}\n"
        + "\n".join(placemarks)
        + "\n</Document>\n</kml>\n"
    )
    output_path.write_text(kml, encoding="utf-8")
