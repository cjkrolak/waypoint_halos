"""Unit tests for waypoint input, geocoding, isochrones, and exports."""

from __future__ import annotations

# built-in imports
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

# third-party imports
import requests
from shapely.geometry import shape

# local imports
from src import main
from tests.helpers import make_input, make_waypoint, square_geometry


class IsochroneTests(unittest.TestCase):
    """Test input parsing, API interactions, feature generation, and exports."""

    def test_load_waypoints_reads_coordinate_and_address_rows(self) -> None:
        """CSV parsing supports both location forms and range types."""
        content = (
            "label,physical_address,latitude,longitude,"
            "distance_seconds,distance_miles\n"
            "GPS,,45,-93,120,\n"
            '"Address","100 Main St, Example, CA",,,,5\n'
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_text(content, encoding="utf-8")
            waypoints = main.load_waypoints(path)

        self.assertEqual(len(waypoints), 2)
        self.assertEqual(waypoints[0].latitude, 45.0)
        self.assertEqual(waypoints[0].distance_seconds, 120)
        self.assertEqual(waypoints[1].physical_address, "100 Main St, Example, CA")
        self.assertEqual(waypoints[1].distance_miles, 5.0)

    def test_load_waypoints_reads_supported_encodings(self) -> None:
        """UTF-8, UTF-8 with BOM, and Windows-1252 preserve waypoint text."""
        content = (
            "label,physical_address,latitude,longitude,"
            "distance_seconds,distance_miles\r\n"
            "Café,,45,-93,120,\r\n"
            "Place,123 O’Brien St,,,,5\r\n"
        )
        for encoding in ("utf-8", "utf-8-sig", "cp1252"):
            with (
                self.subTest(encoding=encoding),
                tempfile.TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "waypoints.csv"
                path.write_bytes(content.encode(encoding))
                waypoints = main.load_waypoints(path)

                self.assertEqual(waypoints[0].label, "Café")
                self.assertEqual(waypoints[1].physical_address, "123 O’Brien St")

    def test_load_waypoints_decodes_windows_text_after_first_buffer(self) -> None:
        """A non-UTF-8 character in a later row still selects Windows-1252."""
        content = (
            "label,physical_address,latitude,longitude,"
            "distance_seconds,distance_miles\n"
            + "A" * 10000
            + ",,45,-93,120,\n"
            + "O’Brien,,45,-93,120,\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_bytes(content.encode("cp1252"))
            waypoints = main.load_waypoints(path)

        self.assertEqual(waypoints[1].label, "O’Brien")

    def test_load_waypoints_reports_unsupported_encoding(self) -> None:
        """Bytes invalid in both supported encodings get an actionable error."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_bytes(b"label,physical_address\n\x81")
            with self.assertRaisesRegex(ValueError, "UTF-8.*Windows-1252"):
                main.load_waypoints(path)

    def test_example_csv_is_valid(self) -> None:
        """The checked-in example input follows the documented CSV schema."""
        example_path = (
            Path(__file__).resolve().parents[1]
            / "data"
            / "waypoints.example.csv"
        )

        waypoints = main.load_waypoints(example_path)

        self.assertEqual(len(waypoints), 2)

    def test_load_waypoints_filters_types(self) -> None:
        """Type filters select trimmed, case-sensitive values; exclusion wins."""
        content = (
            "label,physical_address,latitude,longitude,"
            "distance_seconds,distance_miles,waypoint_type\n"
            "First,,45,-93,120,, park \n"
            "Second,,46,-94,120,,school\n"
            "Third,,47,-95,120,,Park\n"
            "Untyped,,48,-96,120,,\n"
        )
        cases = [
            (frozenset(), frozenset(), ["First", "Second", "Third", "Untyped"]),
            (frozenset({"park", "school"}), frozenset(), ["First", "Second"]),
            (frozenset(), frozenset({"park"}), ["Second", "Third", "Untyped"]),
            (frozenset({"park", "school"}), frozenset({"park"}), ["Second"]),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_text(content, encoding="utf-8")
            for included, excluded, expected in cases:
                with self.subTest(included=included, excluded=excluded):
                    waypoints = main.load_waypoints(
                        path, include_types=included, exclude_types=excluded
                    )
                    self.assertEqual([item.label for item in waypoints], expected)
            self.assertEqual(main.load_waypoints(path)[0].waypoint_type, "park")
            with self.assertRaisesRegex(ValueError, "No waypoint rows match"):
                main.load_waypoints(path, include_types=frozenset({"missing"}))

    def test_type_filter_skips_unselected_rows_before_validation(self) -> None:
        """Excluded rows do not prevent processing valid selected rows."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_text(
                "label,physical_address,latitude,longitude,"
                "distance_seconds,distance_miles,waypoint_type\n"
                "Invalid,,,,,,skip\n"
                "Valid,,45,-93,120,,keep\n",
                encoding="utf-8",
            )
            waypoints = main.load_waypoints(path, exclude_types=frozenset({"skip"}))
            self.assertEqual([waypoint.label for waypoint in waypoints], ["Valid"])
            with self.assertRaisesRegex(ValueError, "either physical_address"):
                main.load_waypoints(path)

    def test_load_waypoints_rejects_missing_or_ambiguous_values(self) -> None:
        """Rows must contain exactly one location and one range value."""
        cases = [
            ("Place,,,,,", "either physical_address"),
            ("Place,Somewhere,45,-93,120,", "either physical_address"),
            ("Place,,45,,120,", "Both latitude and longitude"),
            ("Place,,45,-93,,", "exactly one"),
            ("Place,,45,-93,120,5", "exactly one"),
            ("Place,,91,-93,120,", "Latitude is out of range"),
        ]
        for row, expected_error in cases:
            with self.subTest(row=row), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "waypoints.csv"
                path.write_text(
                    "label,physical_address,latitude,longitude,"
                    "distance_seconds,distance_miles\n" + row + "\n",
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(ValueError, expected_error):
                    main.load_waypoints(path)

    def test_load_waypoints_reports_missing_input_template(self) -> None:
        """A missing ignored input file points the user to the example."""
        with self.assertRaisesRegex(FileNotFoundError, "waypoints.example.csv"):
            main.load_waypoints(Path("missing-waypoints.csv"))

    def test_google_geocoding_returns_latitude_and_longitude(self) -> None:
        """Google geocoding results are decoded in latitude/longitude order."""
        response = Mock()
        response.json.return_value = {
            "status": "OK",
            "results": [
                {"geometry": {"location": {"lat": 37.4, "lng": -122.1}}}
            ],
        }
        with patch("src.main.requests.get", return_value=response) as get:
            coordinates = main.fetch_google_geocode(
                "100 Main St",
                "google-key",
                "Test",
            )

        self.assertEqual(coordinates, (37.4, -122.1))
        self.assertEqual(get.call_args.kwargs["params"]["address"], "100 Main St")

    def test_google_geocoding_reports_error_details_without_api_key(self) -> None:
        """Google's failure details are included without exposing the API key."""
        response = Mock()
        response.json.return_value = {
            "status": "REQUEST_DENIED",
            "error_message": "Enable the Geocoding API for key google-key.",
            "results": [],
        }
        with patch("src.main.requests.get", return_value=response):
            with self.assertRaises(ValueError) as error:
                main.fetch_google_geocode("100 Main St", "google-key", "Test")

        message = str(error.exception)
        self.assertIn("Test: REQUEST_DENIED", message)
        self.assertIn("Enable the Geocoding API for key [REDACTED].", message)
        self.assertNotIn("google-key", message)

    def test_google_geocoding_handles_missing_error_details(self) -> None:
        """Failures without a usable error message retain their status."""
        for detail in (None, "", "  ", {"unexpected": "value"}):
            with self.subTest(detail=detail):
                response = Mock()
                response.json.return_value = {
                    "status": "ZERO_RESULTS",
                    "error_message": detail,
                    "results": [],
                }
                with patch("src.main.requests.get", return_value=response):
                    with self.assertRaises(ValueError) as error:
                        main.fetch_google_geocode("100 Main St", "key", "Test")

                self.assertEqual(
                    str(error.exception),
                    "Google geocoding failed for Test: ZERO_RESULTS",
                )

    def test_ors_geocoding_converts_coordinate_order(self) -> None:
        """ORS GeoJSON coordinates are converted from lon/lat to lat/lon."""
        response = Mock()
        response.json.return_value = {
            "features": [{"geometry": {"coordinates": [-122.1, 37.4]}}],
        }
        with patch("src.main.requests.get", return_value=response) as get:
            coordinates = main.fetch_ors_geocode(
                "100 Main St",
                "ors-key",
                "Test",
            )

        self.assertEqual(coordinates, (37.4, -122.1))
        self.assertEqual(
            get.call_args.kwargs["headers"]["Authorization"],
            "ors-key",
        )

    def test_resolve_waypoint_skips_geocoding_when_coordinates_exist(self) -> None:
        """Provided coordinates are validated and do not call geocoding."""
        with patch("src.main.fetch_google_geocode") as geocode:
            waypoint = main.resolve_waypoint(make_input(), "google", "key")

        self.assertEqual((waypoint.lat, waypoint.lon), (45.0, -93.0))
        geocode.assert_not_called()

    def test_waypoint_type_reaches_halo_from_csv(self) -> None:
        """A trimmed type survives parsing, resolution, and feature creation."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_text(
                "label,physical_address,latitude,longitude,"
                "distance_seconds,distance_miles,waypoint_type\n"
                "Place,,45,-93,120,, park \n",
                encoding="utf-8",
            )
            waypoint_input = main.load_waypoints(path)[0]
            waypoint = main.resolve_waypoint(waypoint_input, "google", "key")
            with patch("src.main.fetch_isochrone", return_value=square_geometry()):
                features = main.build_features([waypoint], {"google": "key"})

        self.assertEqual(waypoint.waypoint_type, "park")
        self.assertEqual(features[0]["properties"]["waypoint_type"], "park")
        self.assertNotIn("waypoint_type", features[1]["properties"])

    def test_resolve_waypoint_geocodes_address_input(self) -> None:
        """Address-only input is geocoded using the selected provider."""
        waypoint_input = make_input(
            physical_address="100 Main St",
            latitude=None,
            longitude=None,
        )
        with patch(
            "src.main.fetch_ors_geocode",
            return_value=(37.4, -122.1),
        ) as geocode:
            waypoint = main.resolve_waypoint(waypoint_input, "ors", "key")

        self.assertEqual((waypoint.lat, waypoint.lon), (37.4, -122.1))
        self.assertEqual(waypoint.provider, "ors")
        geocode.assert_called_once_with("100 Main St", "key", "Test")

    def test_google_request_uses_time_range(self) -> None:
        """Google receives the waypoint's configured time limit."""
        response = Mock()
        response.json.return_value = {"geometry": square_geometry()}
        with patch("src.main.requests.post", return_value=response) as post:
            geometry = main.fetch_google_isochrone(
                make_waypoint(distance_seconds=180),
                "test-key",
            )

        self.assertEqual(geometry, square_geometry())
        self.assertEqual(
            post.call_args.kwargs["json"]["travelDuration"],
            "180s",
        )
        self.assertEqual(
            post.call_args.kwargs["json"]["location"],
            {"latitude": 45.0, "longitude": -93.0},
        )
        self.assertNotIn("origin", post.call_args.kwargs["json"])

    def test_google_response_geojson_builds_features(self) -> None:
        """Google's nested MultiPolygon survives feature and union generation."""
        geometry = {
            "type": "MultiPolygon",
            "coordinates": [
                [
                    [[0, 0], [4, 0], [4, 4], [0, 4], [0, 0]],
                    [[1, 1], [1, 2], [2, 2], [2, 1], [1, 1]],
                ],
                [[[5, 0], [6, 0], [6, 1], [5, 1], [5, 0]]],
            ],
        }
        response = Mock()
        response.json.return_value = {"isochrone": {"geoJson": geometry}}
        with patch("src.main.requests.post", return_value=response):
            features = main.build_features([make_waypoint()], {"google": "key"})

        self.assertEqual(len(features), 2)
        self.assertTrue(shape(features[0]["geometry"]).equals(shape(geometry)))
        self.assertTrue(shape(features[1]["geometry"]).equals(shape(geometry)))

    def test_google_response_legacy_formats_and_invalid_shapes(self) -> None:
        """Existing response formats remain supported and bad shapes fail clearly."""
        geometry = square_geometry()
        for data in (
            {"geometry": geometry},
            {"isochrone": {"geometry": geometry}},
            {"polygon": geometry},
        ):
            with self.subTest(data=data):
                self.assertEqual(
                    main._google_geometry_from_response(data, "Test"), geometry
                )

        for data in (
            {},
            {"isochrone": None},
            {"isochrone": {}},
            {"isochrone": {"geoJson": None}},
        ):
            with self.subTest(data=data):
                with self.assertRaisesRegex(
                    ValueError, "Unexpected Isochrones API response keys for Test"
                ):
                    main._google_geometry_from_response(data, "Test")

    def test_isochrone_http_errors_include_safe_provider_details(self) -> None:
        """Provider diagnostics preserve the HTTP response but redact keys."""
        for body in (
            b'{"error":{"status":"INVALID_ARGUMENT",'
            b'"message":"Invalid location for secret-key"}}',
            b"Invalid location for secret-key",
        ):
            with self.subTest(body=body):
                response = requests.Response()
                response.status_code = 400
                response.url = main.GOOGLE_ISOCHRONE_URL
                response._content = body
                with patch("src.main.requests.post", return_value=response):
                    with self.assertRaises(requests.HTTPError) as raised:
                        main.fetch_google_isochrone(make_waypoint(), "secret-key")
                self.assertIn("Invalid location", str(raised.exception))
                self.assertNotIn("secret-key", str(raised.exception))
                self.assertIs(raised.exception.response, response)

    def test_isochrone_http_error_with_empty_body(self) -> None:
        """A missing error body still reports the HTTP status."""
        response = requests.Response()
        response.status_code = 400
        response.url = main.GOOGLE_ISOCHRONE_URL
        response._content = b""
        with patch("src.main.requests.post", return_value=response):
            with self.assertRaisesRegex(requests.HTTPError, "400 Client Error"):
                main.fetch_google_isochrone(make_waypoint(), "key")

    def test_google_retries_transient_errors_then_succeeds(self) -> None:
        """Google rate limits and server errors retry the same request."""
        for status in (429, 500, 502, 503, 504, 599):
            with self.subTest(status=status):
                failure = requests.Response()
                failure.status_code = status
                failure.url = main.GOOGLE_ISOCHRONE_URL
                failure._content = b"temporary failure"
                success = Mock()
                success.json.return_value = {"geometry": square_geometry()}
                with (
                    patch(
                        "src.main.requests.post",
                        side_effect=[failure, success],
                    ) as post,
                    patch("src.main.random.uniform", return_value=0.25),
                    patch("src.main.time.sleep") as sleep,
                ):
                    geometry = main.fetch_google_isochrone(
                        make_waypoint(), "key"
                    )

                self.assertEqual(geometry, square_geometry())
                self.assertEqual(post.call_count, 2)
                self.assertEqual(post.call_args_list[0], post.call_args_list[1])
                sleep.assert_called_once_with(1.25)

    def test_google_exhausted_retries_report_final_error(self) -> None:
        """Retries are bounded and retain redacted final provider diagnostics."""
        responses = []
        for attempt in range(4):
            response = requests.Response()
            response.status_code = 500
            response.url = main.GOOGLE_ISOCHRONE_URL
            response._content = (
                f'{{"error":{{"status":"INTERNAL",'
                f'"message":"failure {attempt} secret-key"}}}}'
            ).encode()
            responses.append(response)
        with (
            patch("src.main.requests.post", side_effect=responses) as post,
            patch("src.main.random.uniform", return_value=0.25),
            patch("src.main.time.sleep") as sleep,
        ):
            with self.assertRaises(requests.HTTPError) as raised:
                main.fetch_google_isochrone(make_waypoint(), "secret-key")

        self.assertEqual(post.call_count, 4)
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [1.25, 2.25, 4.25],
        )
        self.assertIs(raised.exception.response, responses[-1])
        self.assertIn("INTERNAL: failure 3 [redacted]", str(raised.exception))
        self.assertNotIn("secret-key", str(raised.exception))

    def test_non_retryable_and_ors_errors_are_not_retried(self) -> None:
        """Google client errors and ORS errors still fail immediately."""
        for provider, status in (
            ("google", 400),
            ("google", 403),
            ("google", 404),
            ("ors", 500),
        ):
            with self.subTest(provider=provider, status=status):
                response = requests.Response()
                response.status_code = status
                response.url = "https://example.com/isochrone"
                response._content = b"failure"
                with (
                    patch("src.main.requests.post", return_value=response) as post,
                    patch("src.main.time.sleep") as sleep,
                ):
                    with self.assertRaises(requests.HTTPError):
                        main.fetch_isochrone(
                            make_waypoint(provider=provider), "key"
                        )
                post.assert_called_once()
                sleep.assert_not_called()

    def test_google_transport_errors_are_not_retried(self) -> None:
        """Transport exceptions continue to propagate without being masked."""
        with (
            patch(
                "src.main.requests.post",
                side_effect=requests.exceptions.Timeout,
            ) as post,
            patch("src.main.time.sleep") as sleep,
        ):
            with self.assertRaises(requests.exceptions.Timeout):
                main.fetch_google_isochrone(make_waypoint(), "key")
        post.assert_called_once()
        sleep.assert_not_called()

    def test_debug_reports_input_before_invalid_row_is_rejected(self) -> None:
        """Debug output identifies the input row even when validation fails."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_text(
                "label,physical_address,latitude,longitude,"
                "distance_seconds,distance_miles\nBad,,45,-93,,\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with redirect_stdout(output):
                with self.assertRaises(ValueError):
                    main.load_waypoints(path, debug=True)
        self.assertIn("Input row 2:", output.getvalue())
        self.assertIn("Bad", output.getvalue())

    def test_load_waypoints_is_quiet_by_default(self) -> None:
        """Input rows are not printed unless debugging is enabled."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "waypoints.csv"
            path.write_text(
                "label,physical_address,latitude,longitude,"
                "distance_seconds,distance_miles\nPlace,,45,-93,120,\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with redirect_stdout(output):
                main.load_waypoints(path)
        self.assertEqual(output.getvalue(), "")

    def test_ors_request_converts_miles_to_meters(self) -> None:
        """ORS distance ranges are sent in meters with distance range type."""
        response = Mock()
        response.json.return_value = {
            "features": [{"geometry": square_geometry()}],
        }
        with patch("src.main.requests.post", return_value=response) as post:
            geometry = main.fetch_ors_isochrone(
                make_waypoint(
                    provider="ors",
                    distance_seconds=None,
                    distance_miles=5,
                ),
                "test-key",
            )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(geometry, square_geometry())
        self.assertEqual(payload["range_type"], "distance")
        self.assertAlmostEqual(payload["range"][0], 8046.72)
        self.assertEqual(payload["locations"], [[-93.0, 45.0]])

    def test_distance_input_selects_ors_automatically(self) -> None:
        """Distance-based rows use ORS even when Google is the default."""
        provider = main._provider_for_waypoint(
            make_input(distance_seconds=None, distance_miles=2),
            "google",
        )

        self.assertEqual(provider, "ors")

    def test_build_features_supports_mixed_range_providers(self) -> None:
        """A batch can include Google time ranges and ORS distance ranges."""
        waypoints = [
            make_waypoint(provider="google"),
            make_waypoint(
                label="Distance",
                provider="ors",
                distance_seconds=None,
                distance_miles=3,
            ),
        ]
        with patch(
            "src.main.fetch_isochrone",
            side_effect=[square_geometry(), square_geometry(2)],
        ):
            features = main.build_features(
                waypoints,
                {"google": "google-key", "ors": "ors-key"},
                request_delay=0,
            )

        self.assertEqual(
            [feature["properties"]["kind"] for feature in features],
            ["halo", "halo", "union"],
        )
        self.assertEqual(features[1]["properties"]["distance_miles"], 3)
        self.assertEqual(len(shape(features[-1]["geometry"]).geoms), 2)

    def test_build_features_with_no_waypoints_returns_empty_list(self) -> None:
        """An empty waypoint list does not call an external provider."""
        with patch("src.main.fetch_isochrone") as fetch:
            features = main.build_features([], {})

        self.assertEqual(features, [])
        fetch.assert_not_called()

    def test_build_features_repairs_invalid_polygons(self) -> None:
        """Invalid provider polygons are repaired before being exported."""
        invalid_geometry = {
            "type": "Polygon",
            "coordinates": [
                [[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]],
            ],
        }
        with patch("src.main.fetch_isochrone", return_value=invalid_geometry):
            features = main.build_features(
                [make_waypoint()],
                {"google": "test-key"},
                include_union=False,
            )

        self.assertTrue(shape(features[0]["geometry"]).is_valid)

    def test_write_geojson_creates_feature_collection(self) -> None:
        """GeoJSON export serializes the supplied features."""
        features = [{"type": "Feature", "properties": {"name": "Test"}}]
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "output.geojson"
            main.write_geojson(features, output_path)
            result = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(
            result,
            {"type": "FeatureCollection", "features": features},
        )

    def test_write_kml_escapes_names_and_writes_valid_xml(self) -> None:
        """KML output is valid XML and escapes waypoint/feature names."""
        waypoint = make_waypoint(label="A & B")
        feature = {
            "type": "Feature",
            "properties": {"name": "Halo & coverage", "kind": "halo"},
            "geometry": square_geometry(),
        }
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "output.kml"
            main.write_kml([waypoint], [feature], output_path)
            root = ET.parse(output_path).getroot()

        namespace = {"kml": "http://www.opengis.net/kml/2.2"}
        names = [
            element.text
            for element in root.findall(".//kml:Placemark/kml:name", namespace)
        ]
        self.assertEqual(names, ["A & B (120 seconds drive)", "Halo & coverage"])

    def test_output_labels_include_each_waypoint_range(self) -> None:
        """GeoJSON labels and KML pins and halos show each configured range."""
        waypoints = [
            make_waypoint(label="Time & place", distance_seconds=120),
            make_waypoint(
                label="Distance",
                provider="ors",
                distance_seconds=None,
                distance_miles=3.0,
            ),
            make_waypoint(
                label="Fraction",
                provider="ors",
                distance_seconds=None,
                distance_miles=1.23456789,
            ),
            make_waypoint(label="Short", distance_seconds=1),
        ]
        expected = [
            "Time & place (120 seconds drive)",
            "Distance (3 mile drive)",
            "Fraction (1.23456789 mile drive)",
            "Short (1 second drive)",
        ]
        with patch("src.main.fetch_isochrone", return_value=square_geometry()):
            features = main.build_features(
                waypoints, {"google": "key", "ors": "key"}, request_delay=0
            )
        with tempfile.TemporaryDirectory() as directory:
            geojson_path = Path(directory) / "output.geojson"
            kml_path = Path(directory) / "output.kml"
            main.write_geojson(features, geojson_path)
            main.write_kml(waypoints, features, kml_path)
            collection = json.loads(geojson_path.read_text(encoding="utf-8"))
            root = ET.parse(kml_path).getroot()

        properties = [feature["properties"] for feature in collection["features"]]
        self.assertEqual([item["name"] for item in properties[:-1]], expected)
        self.assertEqual([item["waypoint"] for item in properties[:-1]], expected)
        self.assertEqual(properties[-1]["name"], "Combined Coverage")
        namespace = {"kml": "http://www.opengis.net/kml/2.2"}
        names = [
            element.text
            for element in root.findall(".//kml:Placemark/kml:name", namespace)
        ]
        self.assertEqual(names, expected + expected + ["Combined Coverage"])

    def test_provider_and_key_configuration_are_validated(self) -> None:
        """Configuration rejects unsupported providers and missing keys."""
        self.assertEqual(main._get_provider({}), "google")
        self.assertEqual(main._get_provider({"ISOCHRONE_PROVIDER": "ORS"}), "ors")
        with self.assertRaisesRegex(ValueError, "ISOCHRONE_PROVIDER"):
            main._get_provider({"ISOCHRONE_PROVIDER": "unknown"})
        with self.assertRaisesRegex(ValueError, "GOOGLE_MAPS_API_KEY"):
            main._get_api_key("google", {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
