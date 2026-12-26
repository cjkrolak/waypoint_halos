"""Tests for configuration and application orchestration."""

# built-in imports
import configparser
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

# third-party imports

# local imports
from src import config, exports, input as waypoint_input, main, models
from tests.helpers import make_input, square_geometry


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
            main._get_path(settings, "INPUT_FILE", main.INPUT_FILE),
            Path("data/waypoint.csv"),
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
                "[waypoint_isochrones.configuration]\n"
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

    def test_ini_requires_only_the_renamed_section(self) -> None:
        """Missing or extra sections report the required configuration name."""
        for content in (
            "[wrong]\n",
            "[waypoint_isochrones.configuration]\n[extra]\n",
        ):
            with (
                self.subTest(content=content),
                tempfile.TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "config.ini"
                path.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(
                    ValueError, r"\[waypoint_isochrones\.configuration\]"
                ):
                    main._load_config({}, path)

    def test_invalid_ini_settings_do_not_fall_back(self) -> None:
        """Invalid or empty INI values are reported rather than ignored."""
        cases = [
            (
                "[waypoint_isochrones.configuration]\nISOCHRONE_PROVIDER = invalid\n",
                "provider",
            ),
            ("[waypoint_isochrones.configuration]\nORS_API_KEY = \n", "key"),
            ("[waypoint_isochrones.configuration]\nINPUT_FILE = \n", "path"),
            ("[waypoint_isochrones.configuration]\nOUTPUT_DIR = \n", "output"),
            ("[waypoint_isochrones.configuration]\nTYPO = value\n", "unknown"),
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
                    "[waypoint_isochrones.configuration]\n"
                    "INPUT_FILE = local.csv\n"
                    "OUTPUT_DIR = nested/results\n"
                    "GOOGLE_MAPS_API_KEY = file-google\n",
                    encoding="utf-8",
                )
                with (
                    patch.dict(
                        os.environ,
                        {
                            "GOOGLE_MAPS_API_KEY": "env-google",
                            "ORS_API_KEY": "env-ors",
                        },
                        clear=True,
                    ),
                    patch("src.main.load_waypoints", return_value=inputs) as load,
                    patch("src.main.resolve_waypoint") as resolve,
                    patch("src.main.build_features", return_value=[]) as build,
                    patch("src.main.write_geojson") as geojson,
                    patch("src.main.write_kml") as kml,
                ):
                    main.main()
            finally:
                os.chdir(original_directory)

        load.assert_called_once_with(
            Path("local.csv"),
            debug=False,
            include_types=frozenset(),
            exclude_types=frozenset(),
        )
        self.assertEqual(
            resolve.call_args_list[0].args, (inputs[0], "google", "file-google")
        )
        self.assertEqual(resolve.call_args_list[1].args, (inputs[1], "ors", "env-ors"))
        self.assertEqual(
            build.call_args.args[1],
            {"google": "file-google", "ors": "env-ors"},
        )
        self.assertEqual(
            geojson.call_args.args[1], Path("nested/results/isochrones.geojson")
        )
        self.assertEqual(kml.call_args.args[2], Path("nested/results/isochrones.kml"))

    def test_main_loads_default_or_configured_csv(self) -> None:
        """The INI input path selects the CSV, or defaults to waypoint.csv."""
        for configured in (False, True):
            with (
                self.subTest(configured=configured),
                tempfile.TemporaryDirectory() as d,
            ):
                original_directory = Path.cwd()
                try:
                    os.chdir(d)
                    Path("data").mkdir()
                    for path, label in (
                        (Path("data/waypoint.csv"), "Default"),
                        (Path("custom.csv"), "Custom"),
                    ):
                        path.write_text(
                            "label,physical_address,latitude,longitude,"
                            f"distance_seconds,distance_miles\n{label},,45,-93,120,\n",
                            encoding="utf-8",
                        )
                    if configured:
                        Path("config.ini").write_text(
                            "[waypoint_isochrones.configuration]\n"
                            "INPUT_FILE = custom.csv\n",
                            encoding="utf-8",
                        )
                    with (
                        patch.dict(
                            os.environ, {"GOOGLE_MAPS_API_KEY": "test-key"}, clear=True
                        ),
                        patch(
                            "src.main.fetch_isochrone", return_value=square_geometry()
                        ) as fetch,
                        redirect_stdout(io.StringIO()),
                    ):
                        main.main()
                    self.assertEqual(
                        fetch.call_args.args[0].label,
                        "Custom" if configured else "Default",
                    )
                finally:
                    os.chdir(original_directory)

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

    def test_type_filter_settings(self) -> None:
        """Type lists preserve case, trim whitespace, and reject empty entries."""
        self.assertEqual(main._get_type_filter({}, "WAYPOINT_TYPES_INCLUDE"), set())
        self.assertEqual(
            main._get_type_filter(
                {"WAYPOINT_TYPES_INCLUDE": " park, School,park "},
                "WAYPOINT_TYPES_INCLUDE",
            ),
            {"park", "School"},
        )
        for value in ("", " ", "park,", ",park", "park, ,school"):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "WAYPOINT_TYPES_INCLUDE"),
            ):
                main._get_type_filter(
                    {"WAYPOINT_TYPES_INCLUDE": value}, "WAYPOINT_TYPES_INCLUDE"
                )

    def test_type_colors_are_validated(self) -> None:
        """Color mappings preserve type case and require hexadecimal RGB."""
        self.assertEqual(main._get_type_colors({}), {})
        self.assertEqual(
            main._get_type_colors(
                {"WAYPOINT_TYPE_COLORS": '{"Park & school": "#12aBcD", "": "#000000"}'}
            ),
            {"Park & school": "12abcd", "": "000000"},
        )
        for value in (
            "",
            "{}",
            "[]",
            '["park", "#123456"]',
            '{"park": "red"}',
            '{"park": "#123"}',
            '{"park": "#12345g"}',
            '{" park": "#123456"}',
            '{"park": 123}',
            '{"park": "#123456", "park": "#654321"}',
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "WAYPOINT_TYPE_COLORS"),
            ):
                main._get_type_colors({"WAYPOINT_TYPE_COLORS": value})

    def test_main_exports_configured_colors(self) -> None:
        """INI color choices reach both outputs before any provider requests."""
        with tempfile.TemporaryDirectory() as directory:
            original_directory = Path.cwd()
            try:
                os.chdir(directory)
                Path("config.ini").write_text(
                    "[waypoint_isochrones.configuration]\n"
                    'WAYPOINT_TYPE_COLORS = {"park": "#123456"}\n'
                    "GOOGLE_MAPS_API_KEY = test-key\n"
                    "INPUT_FILE = local.csv\n",
                    encoding="utf-8",
                )
                Path("local.csv").write_text(
                    "label,physical_address,latitude,longitude,"
                    "distance_seconds,distance_miles,waypoint_type\n"
                    "Park,,45,-93,120,,park\n",
                    encoding="utf-8",
                )
                with (
                    patch.dict(os.environ, {}, clear=True),
                    patch("src.main.fetch_isochrone", return_value=square_geometry()),
                    redirect_stdout(io.StringIO()),
                ):
                    main.main()
                self.assertIn("#123456", Path("output/isochrones.geojson").read_text())
                self.assertIn("a6563412", Path("output/isochrones.kml").read_text())
            finally:
                os.chdir(original_directory)

    def test_main_filters_before_requesting_providers(self) -> None:
        """INI filters are applied before determining API keys and requests."""
        with tempfile.TemporaryDirectory() as directory:
            original_directory = Path.cwd()
            try:
                os.chdir(directory)
                Path("config.ini").write_text(
                    "[waypoint_isochrones.configuration]\n"
                    "INPUT_FILE = local.csv\n"
                    "GOOGLE_MAPS_API_KEY = file-google\n"
                    "WAYPOINT_TYPES_INCLUDE = park, school\n"
                    "WAYPOINT_TYPES_EXCLUDE = school\n",
                    encoding="utf-8",
                )
                Path("local.csv").write_text(
                    "label,physical_address,latitude,longitude,"
                    "distance_seconds,distance_miles,waypoint_type\n"
                    "Park,,45,-93,120,,park\n"
                    "School,,46,-94,,2,school\n",
                    encoding="utf-8",
                )
                with (
                    patch.dict(
                        os.environ, {"WAYPOINT_TYPES_INCLUDE": "school"}, clear=True
                    ),
                    patch(
                        "src.main.fetch_isochrone", return_value=square_geometry()
                    ) as fetch,
                    redirect_stdout(io.StringIO()),
                ):
                    main.main()
                self.assertEqual(fetch.call_count, 1)
                self.assertEqual(fetch.call_args.args[0].label, "Park")
                self.assertTrue(Path("output/isochrones.geojson").is_file())
            finally:
                os.chdir(original_directory)

    def test_main_debug_traces_rows_and_processing(self) -> None:
        """INI debug traces each row and request without exposing API keys."""
        with tempfile.TemporaryDirectory() as directory:
            original_directory = Path.cwd()
            try:
                os.chdir(directory)
                Path("config.ini").write_text(
                    "[waypoint_isochrones.configuration]\n"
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
            "Input row 2:",
            "Input row 3:",
            "Parsed row 2:",
            "Parsed row 3:",
            "Resolving waypoint First",
            "Resolved waypoint:",
            "Requesting isochrone for First",
            "Requesting isochrone for Second",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("private-key", text)

    def test_main_reexports_extracted_interfaces(self) -> None:
        """Existing imports keep the same objects as the focused modules."""
        self.assertIs(main.WaypointInput, models.WaypointInput)
        self.assertIs(main.Waypoint, models.Waypoint)
        self.assertIs(main.load_waypoints, waypoint_input.load_waypoints)
        self.assertIs(main.write_geojson, exports.write_geojson)
        self.assertIs(main.write_kml, exports.write_kml)
        self.assertIs(main._load_config, config._load_config)
