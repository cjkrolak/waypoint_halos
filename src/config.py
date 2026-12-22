"""Load and validate application configuration."""

from __future__ import annotations

# built-in imports
import configparser
import json
import re
from pathlib import Path

# third-party imports

# local imports
from .models import Provider

CONFIG_FILE = Path("config.ini")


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

    if parser.sections() != ["waypoint_isochrones.configuration"]:
        raise ValueError(
            f"{config_path} must contain a [waypoint_isochrones.configuration] section"
        )
    allowed = {
        "ISOCHRONE_PROVIDER",
        "GOOGLE_MAPS_API_KEY",
        "ORS_API_KEY",
        "INPUT_FILE",
        "OUTPUT_DIR",
        "DEBUG",
        "WAYPOINT_TYPES_INCLUDE",
        "WAYPOINT_TYPES_EXCLUDE",
        "WAYPOINT_TYPE_COLORS",
    }
    for name, value in parser.items("waypoint_isochrones.configuration"):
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


def _get_type_filter(settings: dict[str, str], name: str) -> frozenset[str]:
    """Read an optional comma-separated set of waypoint types."""
    if name not in settings:
        return frozenset()
    types = [item.strip() for item in settings[name].split(",")]
    if any(not item for item in types):
        raise ValueError(f"{name} must contain a comma-separated list of types")
    return frozenset(types)


def _get_type_colors(settings: dict[str, str]) -> dict[str, str]:
    """Read case-sensitive waypoint type to hexadecimal RGB color mappings."""
    if "WAYPOINT_TYPE_COLORS" not in settings:
        return {}
    try:
        pairs = json.loads(
            settings["WAYPOINT_TYPE_COLORS"],
            object_pairs_hook=lambda items: items,
        )
    except (ValueError, TypeError) as error:
        raise ValueError("WAYPOINT_TYPE_COLORS must be a JSON object") from error
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("WAYPOINT_TYPE_COLORS must be a non-empty JSON object")
    colors = {}
    for pair in pairs:
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise ValueError("WAYPOINT_TYPE_COLORS must be a JSON object")
        name, value = pair
        if (
            not isinstance(name, str)
            or name != name.strip()
            or name in colors
            or not isinstance(value, str)
            or not re.fullmatch(r"#[0-9a-fA-F]{6}", value)
        ):
            raise ValueError(
                "WAYPOINT_TYPE_COLORS requires unique type names and #RRGGBB colors"
            )
        colors[name] = value[1:].lower()
    return colors


def _get_api_key(provider: Provider, environment: dict[str, str]) -> str:
    """Read the selected provider's API key or raise an actionable error."""
    variable = "GOOGLE_MAPS_API_KEY" if provider == "google" else "ORS_API_KEY"
    api_key = environment.get(variable)
    if not api_key or not api_key.strip():
        raise ValueError(f"Set {variable} in config.ini or the environment")
    return api_key
