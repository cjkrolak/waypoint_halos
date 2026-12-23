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
        features.append(
            {
                "type": "Feature",
                "properties": {"name": "Combined", "kind": "union"},
                "geometry": square_geometry(),
            }
        )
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
        self.assertEqual([halo["properties"]["waypoint_type"] for halo in halos], types)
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
            self.assertEqual(styles[style_id], f"a6{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}")
        for halo in halos:
            self.assertEqual(halo["properties"]["fill-opacity"], 0.65)
        self.assertEqual(placemarks[-1].find("kml:styleUrl", ns).text, "#unionStyle")

    def test_untyped_and_many_types_get_distinct_colors(self) -> None:
        """Legacy untyped features retain their fill; a large palette has no ties."""
        self.assertEqual(_halo_colors([{"properties": {}}]), {"": "ffaa00"})
        features = [
            {"properties": {"kind": "halo", "waypoint_type": str(index)}}
            for index in range(2000)
        ]
        self.assertEqual(len(set(_halo_colors(features).values())), len(features))

    def test_configured_colors_and_type_data_are_exported(self) -> None:
        """Both formats share overrides and expose type data for a legend."""
        types = ["Park & school", "office", "", "third"]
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
        configured = {"Park & school": "e62e2e", "": "123456"}
        colors = _halo_colors(features, configured)
        self.assertEqual(colors["Park & school"], "e62e2e")
        self.assertEqual(colors[""], "123456")
        self.assertEqual(len(set(colors.values())), len(types))
        self.assertEqual(colors, _halo_colors(list(reversed(features)), configured))
        for waypoint_type in ("office", "third"):
            rgb = colors[waypoint_type]
            red, green, blue = (int(rgb[i : i + 2], 16) for i in (0, 2, 4))
            self.assertGreater(
                (red - 230) ** 2 + (green - 46) ** 2 + (blue - 46) ** 2,
                40**2,
            )
        with tempfile.TemporaryDirectory() as directory:
            geojson = Path(directory) / "output.geojson"
            kml = Path(directory) / "output.kml"
            write_geojson(features, geojson, configured)
            write_kml([], features, kml, configured)
            collection = json.loads(geojson.read_text(encoding="utf-8"))
            root = ET.parse(kml).getroot()
        ns = {"kml": "http://www.opengis.net/kml/2.2"}
        description = root.find(".//kml:Document/kml:description", ns).text
        self.assertTrue(description.startswith("Waypoint type colors:\n"))
        for waypoint_type, rgb in colors.items():
            self.assertIn(f"{waypoint_type or '(untyped)'}: #{rgb}", description)
        placemarks = root.findall(".//kml:Placemark", ns)
        styles = {
            style.attrib["id"]: style.find("kml:PolyStyle/kml:color", ns).text
            for style in root.findall(".//kml:Style[kml:PolyStyle]", ns)
        }
        for waypoint_type, feature, placemark in zip(
            types, collection["features"], placemarks
        ):
            rgb = colors[waypoint_type]
            self.assertEqual(feature["properties"]["fill"], f"#{rgb}")
            self.assertEqual(
                placemark.find(
                    "kml:ExtendedData/kml:Data[@name='waypoint_type']/kml:value",
                    ns,
                ).text
                or "",
                waypoint_type,
            )
            style_id = placemark.find("kml:styleUrl", ns).text[1:]
            self.assertEqual(styles[style_id], f"a6{rgb[4:6]}{rgb[2:4]}{rgb[:2]}")
