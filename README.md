# Waypoint Isochrones

Waypoint Isochrones creates driving-time or driving-distance isochrone polygons
around waypoints. It geocodes addresses when needed, requests polygons from
Google or openrouteservice (ORS), then exports the individual halos and
combined coverage as GeoJSON and KML.

## Requirements

- Python 3.13 or newer
- A Google Maps Platform API key, ORS API key, or both, depending on the input
- Dependencies listed in [`requirements.txt`](requirements.txt)

Install dependencies:

```powershell
python -m pip install -r requirements.txt
```

## Prepare waypoint input

Copy [`data/waypoints.example.csv`](data/waypoints.example.csv) to
`data/waypoint.csv`, then edit the copy. The default input file is listed in
[`.gitignore`](.gitignore) because it may contain private addresses. The example
file is safe to keep under version control. Custom input files are not
automatically ignored; keep them out of version control if they contain private
information.

Save the CSV as UTF-8 (with or without a BOM) or Windows-1252. UTF-8 is
preferred; files that are not valid UTF-8 are decoded as Windows-1252.

Each CSV row has these columns, in this order:

| Column | Required value |
| --- | --- |
| `label` | A short name for the waypoint. |
| `physical_address` | An address, when coordinates are not supplied. |
| `latitude` | Latitude, when using GPS coordinates. |
| `longitude` | Longitude, when using GPS coordinates. |
| `distance_seconds` | Positive travel-time limit in seconds. |
| `distance_miles` | Positive travel-distance limit in miles. |
| `waypoint_type` | Optional type for filtering and shading, such as `access` or `office`. |

For each row, provide exactly one location: either `physical_address` or both
`latitude` and `longitude`. Provide exactly one range: either
`distance_seconds` or `distance_miles`. Leave unused cells empty. For example,
a coordinate-based 120-second waypoint has values in `label`, `latitude`,
`longitude`, and `distance_seconds`; an address-based 5-mile waypoint has
values in `label`, `physical_address`, and `distance_miles`.
The `waypoint_type` column may be omitted from older CSV files; missing or
empty values are treated as untyped.

The script geocodes address rows automatically. Coordinate rows are sent
directly to the selected routing provider. Google supports time-based
isochrones; rows using `distance_miles` automatically use ORS, which expects
distances in meters (the script converts miles). Therefore, set an ORS API key
when the input contains any distance-based rows.

## Configure and run

If you already have a `config.ini`, update its section header to
`[waypoint_isochrones.configuration]`.

Copy [`config.example.ini`](config.example.ini) to `config.ini` in the project
root. Uncomment and edit the settings you want to use, for example:

```ini
[waypoint_isochrones.configuration]
ISOCHRONE_PROVIDER = ors
ORS_API_KEY = your-ors-api-key
INPUT_FILE = data/my-waypoints.csv
OUTPUT_DIR = output
```

For Google time-based isochrones, configure its API key instead:

```ini
[waypoint_isochrones.configuration]
ISOCHRONE_PROVIDER = google
GOOGLE_MAPS_API_KEY = your-google-api-key
```

Set `INPUT_FILE` to use a different CSV path, including the previous default
`data/waypoints.csv` if you already have one.

`config.ini` is optional and ignored by Git because it can contain API keys.
Never commit API keys or private waypoint files. Each uncommented INI setting
takes precedence over the environment variable of the same name; omitted
settings fall back to the environment, then to the defaults below. Empty INI
values do not fall back and are invalid. Paths are relative to the current
working directory unless absolute.

| Setting | Default | Description |
| --- | --- | --- |
| `ISOCHRONE_PROVIDER` | `google` | Provider for time-based rows. |
| `GOOGLE_MAPS_API_KEY` | None | Google API key, when needed. |
| `ORS_API_KEY` | None | ORS API key, when needed. |
| `INPUT_FILE` | `data/waypoint.csv` | Waypoint CSV path. |
| `OUTPUT_DIR` | `output` | Directory for generated files. |
| `DEBUG` | `false` | Print input rows and waypoint processing details. |
| `WAYPOINT_TYPES_INCLUDE` | None | Comma-separated types to include. |
| `WAYPOINT_TYPES_EXCLUDE` | None | Comma-separated types to exclude. |
| `WAYPOINT_TYPE_COLORS` | None | JSON object mapping types to RGB colors. |

By default all waypoint types, including untyped rows, are included. Set either
filter or both to select rows before validation and API requests. Type matching
is case-sensitive, and surrounding whitespace is ignored. When both filters
are set, a row must match the include list and must not match the exclude list;
exclusion takes precedence. Untyped rows do not match either list. Omit a
setting to disable that filter; empty settings or empty list entries are
invalid. An error is reported if no rows match.

Set specific halo colors using a JSON object on one line, for example:

```ini
WAYPOINT_TYPE_COLORS = {"access": "#ff0000", "office": "#0066ff", "": "#ffaa00"}
```

Type names match the CSV exactly, including case; `""` selects untyped rows.
Choose any six-digit hexadecimal RGB color from `#000000` through `#ffffff`,
for example red `#ff0000`, green `#00aa00`, blue `#0066ff`, purple `#800080`,
or orange `#ffaa00`. Color names and three-digit codes are not accepted.
Invalid mappings are errors. Types without a configured color are assigned
automatically, taking configured colors into account; explicitly configured
colors are not changed, even if they are similar or identical. With many types,
some colors necessarily become similar.

Set `DEBUG = true` in the INI file to trace each CSV row as it is read,
validated, resolved, and sent for an isochrone. Boolean values `true`/`false`,
`yes`/`no`, `on`/`off`, and `1`/`0` are accepted. Debug output includes
addresses and coordinates, so treat it as private.

Alternatively, omit `config.ini` and set environment variables. For example,
Google is the default provider for time-based rows:

```powershell
$env:GOOGLE_MAPS_API_KEY = "your-google-api-key"
python -m src.main
```

To use ORS for time-based rows as well:

```powershell
$env:ISOCHRONE_PROVIDER = "ors"
$env:ORS_API_KEY = "your-ors-api-key"
python -m src.main
```

The provider setting must be `google` or `ors`; it also selects which provider
geocodes time-based address rows. Distance-based rows use ORS for both
geocoding and isochrones, so set `ORS_API_KEY` for these rows regardless of
`ISOCHRONE_PROVIDER`. A mixed input file using Google for time ranges and ORS
for distance ranges needs both API keys.

If Google geocoding returns `REQUEST_DENIED`, check the error details printed
with the status. Confirm that the Geocoding API is enabled for the key's
Google Cloud project, billing is enabled, and the key's API and application
restrictions allow Geocoding API requests from this application. Geocoding
requires separate API access from isochrone requests. Never share your API key
when reporting an error.

Isochrone HTTP errors include the provider's response details when available.
Google isochrone requests automatically retry HTTP 429 and 5xx responses up to
three times with exponential backoff and jitter. If the error persists, the
last error is reported; retrying cannot resolve a persistent provider failure.
Review error details for private information before sharing them.

Results are written to `OUTPUT_DIR` (`output/` by default):

- `isochrones.geojson` — a FeatureCollection containing each waypoint polygon
  and a combined-coverage polygon.
- `isochrones.kml` — waypoint pins and polygons for Google Earth and compatible
  mapping tools.

  Halo polygons are shaded by `waypoint_type`: matching types share a color,
  distinct types (including untyped rows) receive different colors, and combined
  coverage retains its own style. Colors are assigned in sorted type order for
  the selected rows, so they may change when the set of types changes. GeoJSON
  includes the type and Simple Style color properties; styling depends on the
  viewer. KML contains the corresponding polygon styles. Halo fills use 65%
  opacity (approximately 65% in KML); combined coverage retains its own style.

The KML document description lists the type-to-color legend. To display a
legend in Google My Maps, import the KML into a layer, click the layer's
**Style** control, and under **Group places by** choose the `waypoint_type`
data column. My Maps displays categories in the layer sidebar; pins, combined
coverage, and untyped halos have no type value. Grouping may replace imported
colors: use the style control for each category to set it to the desired
color. My Maps does not automatically show the KML document description as a
map legend.

Waypoint labels include their driving limit, such as `Waypoint 1 (120 seconds
drive)` or `Waypoint 2 (3 mile drive)`. GeoJSON halo `name` and `waypoint`
properties and KML pin and halo names use these labels; combined coverage
retains its own name.

## Set up providers and plot results

### Google

1. Sign in with a Google account and open the
   [Google Cloud console](https://console.cloud.google.com/). Use the project
   selector to create and select a project.
2. In **Billing**, create or select a billing account and link it to the
   project. Review Google's pricing and quotas before making requests.
3. In **APIs & Services > Library**, enable **Isochrones API** and
   **Geocoding API** for the project. Geocoding is needed for address-based
   Google rows; coordinate-only Google rows do not need it.
4. In **APIs & Services > Credentials**, create an API key. Restrict it to
   the APIs needed above and use application restrictions compatible with
   requests from this script. Set `GOOGLE_MAPS_API_KEY` as described in
   [Configure and run](#configure-and-run). Keep the key private.

See the [Google Maps Platform setup guide](https://developers.google.com/maps/get-started/)
and [Isochrones API setup](https://developers.google.com/maps/documentation/isochrones/get-api-key)
for details. Before generating or plotting results, review Google's
[Isochrones](https://developers.google.com/maps/documentation/isochrones/policies)
and [Geocoding](https://developers.google.com/maps/documentation/geocoding/policies)
policies, including restrictions on storage, display, and attribution.

### openrouteservice (ORS)

1. Sign up for a [HeiGIT account](https://account.heigit.org/signup) and
   activate it using the confirmation email.
2. Sign in to the account dashboard and copy the provided key from the
   **API Key** tab. Review the service's usage limits and pricing.
3. Set `ORS_API_KEY` to the key and set `ISOCHRONE_PROVIDER = ors` for
   time-based rows, as shown in [Configure and run](#configure-and-run).
   ORS also handles all distance-based rows; address rows require ORS
   geocoding in addition to its isochrones service. No Google Cloud project
   or billing account is needed when using only ORS.

See the [HeiGIT API page](https://api.heigit.org/) for account and API
information, including applicable terms and attribution requirements.

### Plot the exported map

After running `python -m src.main`, use the same plotting steps for output
from either provider:

1. Sign in to [Google My Maps](https://www.google.com/mymaps) and select
   **Create a new map**.
2. In the new map, select **Import** in the default layer (or add a layer
   first), then select the generated `output/isochrones.kml` file. If you
   changed `OUTPUT_DIR`, select `isochrones.kml` from that directory instead.
3. The layer displays waypoint pins, halo polygons, and combined coverage.
   Adjust the map view and layer styling as needed; see the legend instructions
   above for grouping by waypoint type.

My Maps limits unzipped KML files to 5 MB; see its
[import instructions](https://support.google.com/mymaps/answer/3024836?hl=en)
for current limits. You can also open the KML in Google Earth or use
`isochrones.geojson` in a compatible GeoJSON viewer. The output may contain
private locations, so review map sharing settings before sharing it.

## Tests

Unit tests mock geocoding and routing API calls, so they do not require API
keys or network access:

```powershell
python -m unittest discover -s tests -v
```

Pull requests targeting `develop` that add or modify YAML files run the shared
`yamllint` and `yamlfix` actions across the repository. Set the
`SHARED_ACTION_BRANCH` Actions repository variable to a ref in
`cjkrolak/shared_workflows` containing both actions; an unset value fails the
checks. Deletion-only YAML changes do not run these checks. Formatting is
check-only unless the optional
`YAML_FORMATTER_TOKEN` Actions secret is configured. For automatic fixes, use
a repository-scoped token with Contents and Workflows read/write permissions;
fork pull requests remain check-only. See the
[shared workflow guide](https://github.com/cjkrolak/shared_workflows/blob/develop/docs/yaml-quality-checks.md)
for setup details.

The shared Black formatter runs on pushes to `develop`, `feature/**`,
`bugfix/**`, and `hotfix/**` branches and on pull requests targeting `develop`.
The configured `SHARED_ACTION_BRANCH` must also contain the Black action.
Without `BLACK_FORMATTER_TOKEN`, formatting is check-only. To enable automatic
fixes, configure a repository-scoped token with Contents and Pull requests
read/write permissions; fork pull requests remain check-only. See the
[Black formatter guide](https://github.com/cjkrolak/shared_workflows/blob/develop/docs/black-formatter.md)
for details.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) for development and pull request
guidance, and [SECURITY.md](SECURITY.md) for reporting vulnerabilities.

## License

This project is licensed under the [MIT License](LICENSE).
=======