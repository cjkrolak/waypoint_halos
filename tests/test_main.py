"""Unit tests for waypoint input, geocoding, isochrones, and exports."""

from __future__ import annotations

# built-in imports
import configparser
import io
import json
import os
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
        self.assertEqual(names, ["A & B", "Halo & coverage"])

    def test_provider_and_key_configuration_are_validated(self) -> None:
        """Configuration rejects unsupported providers and missing keys."""
        self.assertEqual(main._get_provider({}), "google")
        self.assertEqual(main._get_provider({"ISOCHRONE_PROVIDER": "ORS"}), "ors")
        with self.assertRaisesRegex(ValueError, "ISOCHRONE_PROVIDER"):
            main._get_provider({"ISOCHRONE_PROVIDER": "unknown"})
        with self.assertRaisesRegex(ValueError, "GOOGLE_MAPS_API_KEY"):
            main._get_api_key("google", {})


class ConfigurationTests(unittest.TestCase):
    """Test INI settings and environment fallback."""

    def test_missing_ini_preserves_environment_and_defaults(self) -> None:
        """A missing configuration file preserves the existing behavior."""
        with tempfile.TemporaryDirectory() as directory:
            settings = main._load_config(
                {"ORS_API_KEY": "env-key"},
                Path(directory) / "missing.ini",
            )

        self.assertEqual(settings, {"ORS_API_KEY": "env-key"})
        self.assertEqual(main._get_provider(settings), "google")
        self.assertEqual(
            main._get_path(settings, "INPUT_FILE", main.INPUT_FILE), main.INPUT_FILE
        )
        self.assertEqual(
            main._get_path(settings, "OUTPUT_DIR", Path("output")), Path("output")
        )

    def test_example_ini_preserves_environment(self) -> None:
        """The checked-in template does not mask environment settings."""
        path = Path(__file__).resolve().parents[1] / "config.example.ini"
        environment = {"ISOCHRONE_PROVIDER": "ors", "ORS_API_KEY": "env-key"}

        self.assertEqual(main._load_config(environment, path), environment)

    def test_ini_overrides_environment_per_setting(self) -> None:
        """Only settings present in the INI override environment variables."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.ini"
            path.write_text(
                "[waypoint_halos.configuration]\n"
                "isochrone_provider = ors\n"
                "ors_api_key = file%key\n"
                "input_file = local.csv\n",
                encoding="utf-8",
            )
            environment = {
                "ISOCHRONE_PROVIDER": "google",
                "ORS_API_KEY": "env-key",
                "GOOGLE_MAPS_API_KEY": "google-env-key",
                "INPUT_FILE": "env.csv",
                "OUTPUT_DIR": "env-output",
            }
            settings = main._load_config(environment, path)

        self.assertEqual(main._get_provider(settings), "ors")
        self.assertEqual(main._get_api_key("ors", settings), "file%key")
        self.assertEqual(main._get_api_key("google", settings), "google-env-key")
        self.assertEqual(
            main._get_path(settings, "INPUT_FILE", main.INPUT_FILE), Path("local.csv")
        )
        self.assertEqual(
            main._get_path(settings, "OUTPUT_DIR", Path("output")),
            Path("env-output"),
        )
        self.assertEqual(environment["ORS_API_KEY"], "env-key")

    def test_invalid_ini_settings_do_not_fall_back(self) -> None:
        """Invalid or empty INI values are reported rather than ignored."""
        cases = [
            (
                "[waypoint_halos.configuration]\nISOCHRONE_PROVIDER = invalid\n",
                "provider",
            ),
            ("[waypoint_halos.configuration]\nORS_API_KEY = \n", "key"),
            ("[waypoint_halos.configuration]\nINPUT_FILE = \n", "path"),
            ("[waypoint_halos.configuration]\nOUTPUT_DIR = \n", "output"),
            ("[waypoint_halos.configuration]\nTYPO = value\n", "unknown"),
            ("[wrong]\nkey = value\n", "section"),
            ("not an ini file\n", "syntax"),
        ]
        for content, case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config.ini"
                path.write_text(content, encoding="utf-8")
                environment = {
                    "ISOCHRONE_PROVIDER": "ors",
                    "ORS_API_KEY": "env-key",
                    "INPUT_FILE": "env.csv",
                    "OUTPUT_DIR": "env-output",
                }
                with self.assertRaises((ValueError, configparser.Error)):
                    settings = main._load_config(environment, path)
                    main._get_provider(settings)
                    main._get_api_key("ors", settings)
                    main._get_path(settings, "INPUT_FILE", main.INPUT_FILE)
                    main._get_path(settings, "OUTPUT_DIR", Path("output"))

    def test_main_uses_ini_settings_for_mixed_provider_input(self) -> None:
        """The entry point applies INI paths and keys to both providers."""
        inputs = [
            make_input(),
            make_input(label="Distance", distance_seconds=None, distance_miles=2),
        ]
        with tempfile.TemporaryDirectory() as directory:
            original_directory = Path.cwd()
            try:
                os.chdir(directory)
                Path("config.ini").write_text(
                    "[waypoint_halos.configuration]\n"
                    "INPUT_FILE = local.csv\n"
                    "OUTPUT_DIR = nested/results\n"
                    "GOOGLE_MAPS_API_KEY = file-google\n",
                    encoding="utf-8",
                )
                with (
                    patch.dict(os.environ, {
                        "GOOGLE_MAPS_API_KEY": "env-google",
                        "ORS_API_KEY": "env-ors",
                    }, clear=True),
                    patch("src.main.load_waypoints", return_value=inputs) as load,
                    patch("src.main.resolve_waypoint") as resolve,
                    patch("src.main.build_features", return_value=[]) as build,
                    patch("src.main.write_geojson") as geojson,
                    patch("src.main.write_kml") as kml,
                ):
                    main.main()
            finally:
                os.chdir(original_directory)

        load.assert_called_once_with(Path("local.csv"), debug=False)
        self.assertEqual(
            resolve.call_args_list[0].args, (inputs[0], "google", "file-google")
        )
        self.assertEqual(
            resolve.call_args_list[1].args, (inputs[1], "ors", "env-ors")
        )
        self.assertEqual(
            build.call_args.args[1],
            {"google": "file-google", "ors": "env-ors"},
        )
        self.assertEqual(
            geojson.call_args.args[1], Path("nested/results/isochrones.geojson")
        )
        self.assertEqual(
            kml.call_args.args[2], Path("nested/results/isochrones.kml")
        )

    def test_debug_setting_is_validated(self) -> None:
        """The debug flag defaults off and rejects malformed settings."""
        self.assertFalse(main._get_debug({}))
        for value in ("true", "YES", "1", "on"):
            self.assertTrue(main._get_debug({"DEBUG": value}))
        for value in ("false", "NO", "0", "off"):
            self.assertFalse(main._get_debug({"DEBUG": value}))
        for value in ("", "sometimes"):
            with self.assertRaisesRegex(ValueError, "DEBUG"):
                main._get_debug({"DEBUG": value})

    def test_main_debug_traces_rows_and_processing(self) -> None:
        """INI debug traces each row and request without exposing API keys."""
        with tempfile.TemporaryDirectory() as directory:
            original_directory = Path.cwd()
            try:
                os.chdir(directory)
                Path("config.ini").write_text(
                    "[waypoint_halos.configuration]\n"
                    "DEBUG = yes\n"
                    "INPUT_FILE = local.csv\n"
                    "GOOGLE_MAPS_API_KEY = private-key\n",
                    encoding="utf-8",
                )
                Path("local.csv").write_text(
                    "label,physical_address,latitude,longitude,"
                    "distance_seconds,distance_miles\n"
                    "First,,45,-93,120,\nSecond,,46,-94,180,\n",
                    encoding="utf-8",
                )
                output = io.StringIO()
                with (
                    patch.dict(os.environ, {}, clear=True),
                    patch("src.main.fetch_isochrone", return_value=square_geometry()),
                    patch("src.main.time.sleep"),
                    redirect_stdout(output),
                ):
                    main.main()
            finally:
                os.chdir(original_directory)
        text = output.getvalue()
        for expected in (
            "Input row 2:", "Input row 3:", "Parsed row 2:", "Parsed row 3:",
            "Resolving waypoint First", "Resolved waypoint:",
            "Requesting isochrone for First", "Requesting isochrone for Second",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("private-key", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
