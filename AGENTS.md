# Waypoint Isochrones Project Guidance

## Project Overview

This Python application requests driving isochrones for configured geographic
waypoints from Google or openrouteservice. It writes the resulting polygons and
optional combined coverage to GeoJSON and KML files.

## Python Conventions

- Keep code compatible with Python 3.13 and newer versions.
- Use descriptive names, type hints, and PEP 257 docstrings for functions and
  classes.
- Keep functions focused and easy to test; extract helpers rather than adding
  deeply nested logic.
- Group imports under `# built-in imports`, `# third-party imports`, and
  `# local imports` sections. Keep `__future__` imports before these sections.
- Follow PEP 8, use four spaces for indentation, and keep lines within 88
  characters.
- Keep blank lines empty and remove trailing whitespace.

## Configuration and Error Handling

- Read API keys from environment variables; never commit credentials.
- Keep external API calls mockable in tests and allow HTTP/API errors to surface
  with useful context.
- Validate user-provided configuration rather than silently selecting a
  fallback.

## Tests and Documentation

- Add focused `unittest` cases for behavior and edge cases introduced or
  changed. Mock external API calls in unit tests.
- Run tests with `python -m unittest discover -s tests -v`.
- Update `README.md` when command-line usage, configuration, or outputs change.
