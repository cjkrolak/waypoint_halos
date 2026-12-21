"""Tests for export edge cases."""

# built-in imports
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

# third-party imports

# local imports
from src.exports import write_kml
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
