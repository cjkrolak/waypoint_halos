"""Tests for export edge cases."""

# built-in imports
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

# third-party imports

# local imports
from src.exports import _halo_colors, write_geojson, write_kml
from tests.helpers import square_geometry


class ExportTests(unittest.TestCase):
    """Test KML geometry serialization."""

    def test_kml_preserves_multipolygon_and_inner_ring(self) -> None:
        """Combined coverage may contain separate polygons and holes."""
        outer = square_geometry()["coordinates"][0]
        inner = [
            [0.2, 0.2],
            [0.2, 0.8],
            [0.8, 0.8],
            [0.8, 0.2],
            [0.2, 0.2],
        ]
        feature = {
            "type": "Feature",
            "properties": {"name": "Combined", "kind": "union"},
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": [[outer, inner], [square_geometry(2)["coordinates"][0]]],
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "output.kml"
            write_kml([], [feature], path)
            root = ET.parse(path).getroot()

        ns = {"kml": "http://www.opengis.net/kml/2.2"}
        self.assertEqual(len(root.findall(".//kml:Polygon", ns)), 2)
        self.assertEqual(len(root.findall(".//kml:innerBoundaryIs", ns)), 1)
        self.assertEqual(root.find(".//kml:styleUrl", ns).text, "#unionStyle")

    def test_halo_colors_match_types_across_exports(self) -> None:
        """Repeated, distinct, and untyped halos use consistent export colors."""
        types = ["park & school", "office", "park & school", "", "Park & school"]
        features = [
            {
                "type": "Feature",
                "properties": {
                    "name": f"Halo {index}",
                    "kind": "halo",
                    "waypoint_type": waypoint_type,
                },
                "geometry": square_geometry(index * 2),
            }
            for index, waypoint_type in enumerate(types)
        ]
        features.append({
            "type": "Feature",
            "properties": {"name": "Combined", "kind": "union"},
            "geometry": square_geometry(),
        })
        with tempfile.TemporaryDirectory() as directory:
            geojson_path = Path(directory) / "output.geojson"
            kml_path = Path(directory) / "output.kml"
            write_geojson(features, geojson_path)
            write_kml([], features, kml_path)
            collection = json.loads(geojson_path.read_text(encoding="utf-8"))
            root = ET.parse(kml_path).getroot()

        halos = collection["features"][:-1]
        colors = [halo["properties"]["fill"] for halo in halos]
        self.assertEqual(colors[0], colors[2])
        self.assertEqual(len(set(colors)), len(set(types)))
        self.assertEqual(
            [halo["properties"]["waypoint_type"] for halo in halos], types
        )
        self.assertNotIn("fill", collection["features"][-1]["properties"])
        self.assertNotIn("fill", features[0]["properties"])
        self.assertEqual(_halo_colors(features), _halo_colors(list(reversed(features))))

        ns = {"kml": "http://www.opengis.net/kml/2.2"}
        styles = {
            style.attrib["id"]: style.find("kml:PolyStyle/kml:color", ns).text
            for style in root.findall(".//kml:Style[kml:PolyStyle]", ns)
        }
        placemarks = root.findall(".//kml:Placemark", ns)
        for color, placemark in zip(colors, placemarks):
            style_id = placemark.find("kml:styleUrl", ns).text.removeprefix("#")
            rgb = color.removeprefix("#")
            self.assertEqual(styles[style_id], f"55{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}")
        self.assertEqual(placemarks[-1].find("kml:styleUrl", ns).text, "#unionStyle")

    def test_untyped_and_many_types_get_distinct_colors(self) -> None:
        """Legacy untyped features retain their fill; a large palette has no ties."""
        self.assertEqual(_halo_colors([{"properties": {}}]), {"": "ffaa00"})
        features = [
            {"properties": {"kind": "halo", "waypoint_type": str(index)}}
            for index in range(2000)
        ]
        self.assertEqual(len(set(_halo_colors(features).values())), len(features))
